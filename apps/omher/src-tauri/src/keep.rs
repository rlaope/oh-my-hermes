//! TERMINALS programs that keep running across Restart to update (BOUNDARY rule 69). Ideas from 2rami/kasaterm (MIT):
//! a live pseudo-terminal taken over through `SCM_RIGHTS`, its child known only by its pid; code written fresh.
//!
//! Normal operation is untouched: nothing here runs until the person presses Restart to update with Settings ›
//! Terminal "Keep running across updates" on, and only on macOS (below). Then:
//!
//! 1. **Before the install** (`updates::update_install`): omher starts a keeper, its own binary with one fixed argument
//!    ([`KEEPER_FLAG`]), from the app it runs from, before the install swaps that app (the swap renames the bundle away
//!    and deletes it; a process already running from it keeps its executable, as the old omher itself does until it
//!    relaunches). Its standard input is one end of a socket pair: the keeper's only channel to the old omher, and its
//!    life line: closed before a hand-over (the install failed, the old omher died) it exits holding nothing. omher
//!    then holds the output of the TERMINALS rows the page named ([`crate::sessions::Sessions::hold`]): what their
//!    programs print from here goes to the hand-over, not to the page, so the terminal history the page saves next is
//!    exactly what it drew, and the keeper carries on from there.
//! 2. **At the exit** that relaunches omher after the install (`quit_cleanup`): instead of stopping those rows, omher
//!    stops reading them and hands the keeper each one's pseudo-terminal master (a descriptor, sent with
//!    `SCM_RIGHTS`), its link id, size, pid, account variable, shell and Program Resume token, and what it held
//!    ([`Msg::Give`]). Only on the keeper's answer ([`Msg::Held`]) does omher let go of them, without hanging them up
//!    (a pty writer's drop would type `\n` and Ctrl+D into the program, so its writer is never dropped); with no answer
//!    within [`GIVE_WAIT`] it stops them as every quit does. The master never closes, so no program sees a hang-up.
//! 3. **The keeper** reads each terminal into a buffer of at most [`OUT_CAP`] bytes and stops reading a terminal whose
//!    buffer is full (its program then waits on its next write once the system's own terminal buffer is full, as a
//!    paused page holds it back today; nothing is dropped). It writes nothing to a terminal. It listens on a socket in
//!    `~/.omher/keep/` (a folder only this user can enter, 0700, and the socket 0600) and writes there, through a
//!    temporary file and a rename, a one-time token (0600). Nothing about a terminal is written to disk.
//! 4. **The new omher** (`take_back`, at start-up, before its window exists, only the omher holding the run lock):
//!    when that folder is there, it checks the folder and the token file (a real folder and file, this user's, no
//!    other access), reads the token and removes the file, connects, checks that the peer runs as this user, and
//!    sends the token and its protocol version ([`Msg::Take`]). The keeper answers only that: the same version and the
//!    same token, from a peer of the same user, gets [`Msg::Kept`] with the descriptors and the buffered output; the
//!    new omher checks it all and confirms ([`Msg::Got`]), and the keeper removes its socket and folder and exits. Any
//!    other version, a wrong token, a frame it cannot read or anything unexpected is a refusal: the keeper ends every
//!    program it holds and exits, and the new omher restores every row as before (rule 11).
//! 5. The page learns only the link ids of the rows that came back (`window.__OMHER_KEPT__`, the window's
//!    initialization script) and attaches each one (`kept_attach`) instead of starting or resuming anything for it.
//!    Rows nobody attaches within [`CLAIM_WAIT`] are ended.
//!
//! The keeper never outlives [`HOLD_FOR`] after a hand-over: it ends every program it holds (a hang-up to the
//! program's process group, then a kill after 1.5 s) and exits when that time passes, when the hand-back fails or is
//! refused, when it is told to stop ([`Msg::Stop`], or a hang-up, interrupt or terminate signal: a logout or shutdown
//! sends that to every process of the session), and before a hand-over when the old omher's channel closes or after
//! [`WAIT_FOR_GIVE`].
//!
//! A process the keeper or the new omher does not start is known only by its pid: neither can wait for it. Its end is
//! seen by the pid going away (checked every 200 ms; the system's init process reaps it, since its parent, the old
//! omher, has exited), and its exit code is not known: the row shows it ended without one.
//!
//! What the same user's other processes could do: nothing stops a process of the same user from entering the folder,
//! reading the token before omher does, or connecting first. With it, such a process could take the terminals (their
//! output and their input), or make the keeper end them. It could already do that to the person's terminals while
//! omher runs (read their output through the same descriptors in omher's process, signal their programs, type into
//! them through the session's own `/dev/tty*` device), so this adds nothing it did not have. Another user cannot enter
//! the folder, and a peer of another user is refused on both sides.
//!
//! Systems: macOS only. Windows keeps today's behaviour: a pseudo-console handle cannot be passed to another process
//! this way and its programs belong to omher's job object. Linux keeps today's behaviour too: omher updates itself
//! there only as an AppImage, whose files are a mount that goes away with the AppImage's own process, so a keeper run
//! from it would lose its executable under it (and the other Linux packages are updated by hand, so they never take
//! this path).

// off macOS only the page script and `supported` are used: the protocol below is compiled (and its pure tests run) on
// every system, the keeper and the hand-over only on macOS
#![cfg_attr(not(target_os = "macos"), allow(dead_code))]

use serde::{Deserialize, Serialize};
use std::io::Read;
use std::time::Duration;

/// The protocol's version: any other on either side is a refusal (the keeper ends what it holds; rows restore as
/// before). Raised whenever a message or a [`Row`] changes shape (2: a row's shell no longer carries its arguments; 3:
/// a row carries its program's start).
pub const VERSION: u32 = 3;
/// The one argument that turns the omher binary into the keeper (checked in `main` before Tauri starts).
pub const KEEPER_FLAG: &str = "--terminal-keeper";
/// How long the keeper holds the terminals after the hand-over. The new omher takes them at its start-up, a few
/// seconds after the old one exits (LaunchServices relaunches it, its window is made after the take); 90 s covers a
/// slow machine many times over, and kasaterm's app restart gives its relaunch the same 90 s. Programs held longer
/// would be left waiting on output nobody reads.
pub const HOLD_FOR: Duration = Duration::from_secs(90);
/// How long the keeper waits for the hand-over itself: the install runs between its start and the exit, and on a
/// copy of omher the user cannot write the install waits for an administrator's password. It holds nothing meanwhile
/// and exits as soon as the old omher's channel closes, so this is only a last bound.
pub const WAIT_FOR_GIVE: Duration = Duration::from_secs(15 * 60);
/// How long the old omher waits for the keeper's answer before it stops the rows as every quit does.
pub const GIVE_WAIT: Duration = Duration::from_secs(2);
/// How long each step of the new omher's take-back may take (its window waits for it).
pub const TAKE_WAIT: Duration = Duration::from_secs(3);
/// Rows the new page does not attach within this time after the take-back are ended.
pub const CLAIM_WAIT: Duration = Duration::from_secs(60);
/// What the keeper buffers per terminal at most (and the old omher while the install runs). Past it, that terminal is
/// not read until the new omher reads it: its program waits, nothing is dropped. 1 MiB holds about 12,000 lines of a
/// build log.
pub const OUT_CAP: usize = 1024 * 1024;
/// At most this many rows cross (all descriptors go in one message).
pub const ROWS_MAX: usize = 64;
/// The largest message body (the JSON part of a frame).
pub const JSON_MAX: usize = 256 * 1024;
/// A frame starts with these four bytes.
const MAGIC: &[u8; 4] = b"OMHK";
/// The keeper's folder under the home folder, and the names in it.
pub const DIR: &str = ".omher/keep";
pub const SOCKET: &str = "k.sock";
pub const TOKEN: &str = "token";

/// One message. Each carries the sender's [`VERSION`]; descriptors and buffered output travel beside `Give` and
/// `Kept` (one descriptor per row, in row order; the rows' `out` bytes one after another).
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(tag = "m", rename_all = "lowercase")]
pub enum Msg {
    /// old omher → keeper: these rows, their masters and what was held.
    Give { v: u32, rows: Vec<Row> },
    /// keeper → old omher: they are held; let go of them.
    Held { v: u32 },
    /// new omher → keeper: the token from the file.
    Take { v: u32, token: String },
    /// keeper → new omher: the rows, their masters and what was buffered.
    Kept { v: u32, rows: Vec<Row> },
    /// new omher → keeper: taken; exit without ending them.
    Got { v: u32 },
    /// anyone → keeper: end everything and exit.
    Stop { v: u32 },
    /// a refusal.
    No { v: u32 },
}

/// One terminal that crosses. Nothing of what it shows, only what the next omher needs to go on running it.
#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Row {
    /// the TERMINALS row's link id (rule 22), how the page finds its row again
    pub link: String,
    /// the program omher started in it (its process group's id too: the pty made it a session leader)
    pub pid: u32,
    /// when that program started (microseconds since the epoch, the system's process table): every signal and every
    /// look at whether it still runs checks that the pid is still this program ([`program_gone`])
    pub start: i64,
    pub cols: u16,
    pub rows: u16,
    /// the variables it was started with besides the terminal's own: its account's home variable, its link
    pub env: Vec<(String, String)>,
    /// a shell session: the shell it started, so its own prompt is told from a program in its place (fg.rs)
    pub shell: Option<ShellOf>,
    /// a Shell row's Program Resume token and record (program_resume.rs), so its reports still count
    pub resume: Option<ResumeOf>,
    /// how many bytes of buffered output follow for this row
    pub out: u32,
    /// its program was seen ending while the keeper held it
    pub ended: bool,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct ShellOf {
    pub path: String,
    pub name: String,
}

#[derive(Serialize, Deserialize, Debug, Clone, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct ResumeOf {
    pub token: String,
    pub key: String,
    pub run: u64,
}

/// A frame: [`MAGIC`], the JSON length and body, the output length and bytes (all lengths big-endian u32).
pub fn encode(msg: &Msg, out: &[u8]) -> Vec<u8> {
    let json = serde_json::to_vec(msg).unwrap_or_default();
    let mut f = Vec::with_capacity(12 + json.len() + out.len());
    f.extend_from_slice(MAGIC);
    f.extend_from_slice(&(json.len() as u32).to_be_bytes());
    f.extend_from_slice(&json);
    f.extend_from_slice(&(out.len() as u32).to_be_bytes());
    f.extend_from_slice(out);
    f
}

/// The rest of a frame whose first 8 bytes (`head`) were read already: the message and its output. `Err` for anything
/// out of shape: another magic, a body over [`JSON_MAX`], output over what [`ROWS_MAX`] rows may carry, JSON that is
/// not a [`Msg`].
pub fn decode_rest(head: [u8; 8], r: &mut impl Read) -> Result<(Msg, Vec<u8>), String> {
    if &head[..4] != MAGIC {
        return Err("not a keeper frame".into());
    }
    let n = u32::from_be_bytes(head[4..8].try_into().unwrap()) as usize;
    if n == 0 || n > JSON_MAX {
        return Err("frame body out of bounds".into());
    }
    let mut json = vec![0u8; n];
    r.read_exact(&mut json).map_err(|e| e.to_string())?;
    let mut len = [0u8; 4];
    r.read_exact(&mut len).map_err(|e| e.to_string())?;
    let m = u32::from_be_bytes(len) as usize;
    if m > OUT_CAP * ROWS_MAX {
        return Err("frame output out of bounds".into());
    }
    let mut out = vec![0u8; m];
    r.read_exact(&mut out).map_err(|e| e.to_string())?;
    let msg: Msg = serde_json::from_slice(&json).map_err(|e| e.to_string())?;
    Ok((msg, out))
}

fn token_shape(s: &str) -> bool {
    s.len() == 32 && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

fn env_ok(env: &[(String, String)]) -> bool {
    env.len() <= 4
        && env.iter().all(|(k, v)| {
            (1..=64).contains(&k.len()) && k.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_') && v.len() <= 4096 && !v.contains('\0')
        })
}

fn text_ok(s: &str, max: usize) -> bool {
    s.len() <= max && !s.contains('\0')
}

/// Whether `rows` with `out` bytes of output and `fds` descriptors is a hand-over this omher accepts: at most
/// [`ROWS_MAX`] rows, one descriptor each, link ids of rule 22's shape and each once, a pid above 1, a size the pty
/// takes, at most [`OUT_CAP`] bytes each adding up to `out`, and every other field within its bounds.
pub fn check_rows(rows: &[Row], out: usize, fds: usize) -> Result<(), String> {
    if rows.is_empty() || rows.len() > ROWS_MAX {
        return Err("no rows, or too many".into());
    }
    if fds != rows.len() {
        return Err("one descriptor per row".into());
    }
    let mut links: Vec<&str> = Vec::new();
    let mut total = 0usize;
    for r in rows {
        if !crate::term_link::is_link_id(&r.link) || links.contains(&r.link.as_str()) {
            return Err("a row's link id".into());
        }
        links.push(&r.link);
        if r.pid <= 1 || r.start <= 0 || !(2..=1000).contains(&r.cols) || !(2..=500).contains(&r.rows) {
            return Err("a row's pid or size".into());
        }
        if !env_ok(&r.env) {
            return Err("a row's variables".into());
        }
        if let Some(s) = &r.shell {
            if !text_ok(&s.path, 4096) || !text_ok(&s.name, 255) {
                return Err("a row's shell".into());
            }
        }
        if let Some(p) = &r.resume {
            if !token_shape(&p.token) || p.key != r.link {
                return Err("a row's resume token".into());
            }
        }
        if r.out as usize > OUT_CAP {
            return Err("a row's output".into());
        }
        total += r.out as usize;
    }
    if total != out {
        return Err("the output does not add up".into());
    }
    Ok(())
}

/// Equal without telling by its timing how much matched.
pub fn same_token(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

/// The rows that came back, for the page's initialization script: `window.__OMHER_KEPT__ = [<link id>, …];` (link ids
/// only; empty on every system where nothing is kept).
pub fn page_script() -> String {
    let links: Vec<String> = taken_links();
    format!("window.__OMHER_KEPT__ = {};", serde_json::to_string(&links).unwrap_or_else(|_| "[]".into()))
}

#[cfg(target_os = "macos")]
fn taken_links() -> Vec<String> {
    imp::TAKEN.lock().unwrap_or_else(|e| e.into_inner()).iter().map(|t| t.row.link.clone()).collect()
}

#[cfg(not(target_os = "macos"))]
fn taken_links() -> Vec<String> {
    Vec::new()
}

/// Whether this system keeps terminals across an update at all (macOS; see the module's notes).
pub fn supported() -> bool {
    cfg!(target_os = "macos")
}

/// `omher --terminal-keeper`: run as the keeper and return its exit code; `None` for any other command line.
pub fn keeper_main(args: &[std::ffi::OsString]) -> Option<i32> {
    if args.len() != 2 || args[1] != KEEPER_FLAG {
        return None;
    }
    #[cfg(target_os = "macos")]
    return Some(imp::keeper());
    #[cfg(not(target_os = "macos"))]
    return Some(2);
}

#[cfg(target_os = "macos")]
pub use imp::*;

#[cfg(target_os = "macos")]
mod imp {
    use super::*;
    use std::io::Write;
    use std::os::fd::{AsRawFd, FromRawFd, OwnedFd, RawFd};
    use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
    use std::os::unix::net::{UnixListener, UnixStream};
    use std::path::{Path, PathBuf};
    use std::process::{Child, Command, Stdio};
    use std::sync::atomic::{AtomicI32, Ordering};
    use std::sync::Mutex;
    use std::time::Instant;

    use portable_pty::{ChildKiller, MasterPty, PtySize};

    fn euid() -> u32 {
        // SAFETY: geteuid has no preconditions and cannot fail
        unsafe { libc::geteuid() }
    }

    /// The user id of the process at the other end of `s`.
    pub fn peer_uid(s: &UnixStream) -> Option<u32> {
        let (mut uid, mut gid) = (0, 0);
        // SAFETY: a connected unix socket and two out-pointers to locals
        (unsafe { libc::getpeereid(s.as_raw_fd(), &mut uid, &mut gid) } == 0).then_some(uid)
    }

    /// Send `frame` over `s` with `fds` attached to its first bytes (`SCM_RIGHTS`).
    pub fn send(s: &UnixStream, frame: &[u8], fds: &[RawFd]) -> std::io::Result<()> {
        let mut sent = 0;
        if !fds.is_empty() {
            let bytes = std::mem::size_of_val(fds) as u32;
            // SAFETY: CMSG_SPACE is a size computation
            let space = unsafe { libc::CMSG_SPACE(bytes) } as usize;
            let mut cbuf = vec![0u8; space];
            let mut iov = libc::iovec { iov_base: frame.as_ptr() as *mut _, iov_len: frame.len() };
            // SAFETY: a zeroed msghdr is valid; every pointer set below points at a live local
            let mut msg: libc::msghdr = unsafe { std::mem::zeroed() };
            msg.msg_iov = &mut iov;
            msg.msg_iovlen = 1;
            msg.msg_control = cbuf.as_mut_ptr() as *mut _;
            msg.msg_controllen = space as _;
            // SAFETY: the control buffer holds one header of CMSG_SPACE(bytes); the descriptors are copied into it
            let n = unsafe {
                let c = libc::CMSG_FIRSTHDR(&msg);
                (*c).cmsg_level = libc::SOL_SOCKET;
                (*c).cmsg_type = libc::SCM_RIGHTS;
                (*c).cmsg_len = libc::CMSG_LEN(bytes) as _;
                std::ptr::copy_nonoverlapping(fds.as_ptr() as *const u8, libc::CMSG_DATA(c), bytes as usize);
                libc::sendmsg(s.as_raw_fd(), &msg, 0)
            };
            if n < 0 {
                return Err(std::io::Error::last_os_error());
            }
            sent = n as usize;
        }
        (&*s).write_all(&frame[sent..])
    }

    /// [`recv`]'s error when the other side sent nothing at all before it closed or before the wait ran out (a look for
    /// a live keeper, [`keeper_alive`]): no frame, so nothing to refuse.
    pub const NOTHING: &str = "nothing was sent";

    /// Read one frame from `s`, and the descriptors that came with it (at most `max_fds`; more, or a truncated
    /// control message, is an error and closes them all).
    pub fn recv(s: &UnixStream, max_fds: usize) -> Result<(Msg, Vec<u8>, Vec<OwnedFd>), String> {
        let mut head = [0u8; 8];
        let mut got = 0;
        let mut fds: Vec<OwnedFd> = Vec::new();
        let space = unsafe { libc::CMSG_SPACE((ROWS_MAX.max(1) * std::mem::size_of::<RawFd>()) as u32) } as usize;
        while got < head.len() {
            let mut cbuf = vec![0u8; space];
            let mut iov = libc::iovec { iov_base: head[got..].as_mut_ptr() as *mut _, iov_len: head.len() - got };
            // SAFETY: as in `send`
            let mut msg: libc::msghdr = unsafe { std::mem::zeroed() };
            msg.msg_iov = &mut iov;
            msg.msg_iovlen = 1;
            msg.msg_control = cbuf.as_mut_ptr() as *mut _;
            msg.msg_controllen = space as _;
            // SAFETY: the buffers outlive the call
            let n = unsafe { libc::recvmsg(s.as_raw_fd(), &mut msg, 0) };
            if n < 0 {
                let e = std::io::Error::last_os_error();
                if got == 0 && matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) {
                    return Err(NOTHING.into());
                }
                return Err(e.to_string());
            }
            // SAFETY: walking the control messages the kernel wrote into `cbuf`
            unsafe {
                let mut c = libc::CMSG_FIRSTHDR(&msg);
                while !c.is_null() {
                    if (*c).cmsg_level == libc::SOL_SOCKET && (*c).cmsg_type == libc::SCM_RIGHTS {
                        let data = libc::CMSG_DATA(c);
                        let len = (*c).cmsg_len as usize - (data as usize - c as usize);
                        for i in 0..len / std::mem::size_of::<RawFd>() {
                            let fd = std::ptr::read_unaligned((data as *const RawFd).add(i));
                            libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
                            fds.push(OwnedFd::from_raw_fd(fd));
                        }
                    }
                    c = libc::CMSG_NXTHDR(&msg, c);
                }
            }
            if msg.msg_flags & libc::MSG_CTRUNC != 0 {
                return Err("descriptors were cut off".into());
            }
            if n == 0 {
                return Err(if got == 0 { NOTHING.into() } else { "the other side closed".into() });
            }
            got += n as usize;
        }
        if fds.len() > max_fds {
            return Err("descriptors that were not asked for".into());
        }
        let (msg, out) = decode_rest(head, &mut &*s)?;
        Ok((msg, out, fds))
    }

    // ---- the keeper's folder -------------------------------------------------------------------------------

    pub fn dir(home: &Path) -> PathBuf {
        home.join(DIR)
    }

    /// A folder (not a link) of this user that nobody else can enter.
    fn private_dir(p: &Path) -> bool {
        std::fs::symlink_metadata(p).is_ok_and(|m| m.is_dir() && m.uid() == euid() && m.mode() & 0o077 == 0)
    }

    /// The keeper's folder, made or made safe: an existing one must be this user's own folder (then 0700 and emptied of
    /// a dead keeper's files); a link or anyone else's is refused.
    pub(super) fn prepare_dir(home: &Path) -> Result<PathBuf, String> {
        let d = dir(home);
        let parent = d.parent().ok_or("no folder")?;
        if !parent.exists() {
            std::fs::DirBuilder::new().recursive(true).mode(0o700).create(parent).map_err(|e| e.to_string())?;
        }
        match std::fs::symlink_metadata(&d) {
            Ok(m) if m.is_dir() && m.uid() == euid() => {
                std::fs::set_permissions(&d, std::fs::Permissions::from_mode(0o700)).map_err(|e| e.to_string())?;
                for name in [SOCKET, TOKEN, "token.tmp"] {
                    let p = d.join(name);
                    if std::fs::symlink_metadata(&p).is_ok() {
                        std::fs::remove_file(&p).map_err(|e| e.to_string())?;
                    }
                }
            }
            Ok(_) => return Err("the keeper's folder is not this user's own folder".into()),
            Err(_) => std::fs::DirBuilder::new().mode(0o700).create(&d).map_err(|e| e.to_string())?,
        }
        if !private_dir(&d) {
            return Err("the keeper's folder is not private".into());
        }
        Ok(d)
    }

    /// Whether a keeper answers in `home`'s folder now (one at a time).
    pub fn keeper_alive(home: &Path) -> bool {
        UnixStream::connect(dir(home).join(SOCKET)).is_ok()
    }

    fn cleanup(d: &Path) {
        for name in [SOCKET, TOKEN, "token.tmp"] {
            let _ = std::fs::remove_file(d.join(name));
        }
        let _ = std::fs::remove_dir(d);
    }

    // ---- the old omher's side ------------------------------------------------------------------------------

    /// A keeper this omher started, waiting for the hand-over.
    pub struct Keeper {
        ctl: UnixStream,
        child: Option<Child>,
    }

    impl Keeper {
        /// Start the keeper from this binary (`exe`), with nothing but `HOME` in its environment. Refused while
        /// another keeper answers.
        pub fn start(exe: &Path, home: &Path) -> Result<Keeper, String> {
            crate::session_end::may_start()?;
            if keeper_alive(home) {
                return Err("another keeper holds terminals".into());
            }
            let mut cmd = Command::new(exe);
            cmd.arg(KEEPER_FLAG).env_clear().env("HOME", home);
            // as every program omher starts (nothing inside an AppImage, where this never runs)
            crate::appimage::host_env(&mut cmd);
            Keeper::run(cmd)
        }

        /// Start `cmd` as the keeper: its standard input is the channel, its output goes nowhere.
        pub(crate) fn run(mut cmd: Command) -> Result<Keeper, String> {
            let (ours, theirs) = UnixStream::pair().map_err(|e| e.to_string())?;
            let child = cmd.stdin(Stdio::from(OwnedFd::from(theirs))).stdout(Stdio::null()).stderr(Stdio::null()).spawn().map_err(|e| e.to_string())?;
            Ok(Keeper { ctl: ours, child: Some(child) })
        }

        /// The keeper's process (the tests signal it and wait for it).
        #[cfg(test)]
        pub(crate) fn child(&mut self) -> &mut Child {
            self.child.as_mut().unwrap()
        }

        #[cfg(test)]
        pub(crate) fn take_child(&mut self) -> Option<Child> {
            self.child.take()
        }

        /// Hand over `rows`, their masters (`fds`, borrowed: the kernel passes copies) and `out`. True only on the
        /// keeper's [`Msg::Held`] within [`GIVE_WAIT`]: then the caller lets go of them; otherwise it keeps them, and
        /// the keeper is ended at once: copies of the masters it has not read (still in its socket's queue) would keep
        /// the terminals open, and a program that ends with output nobody reads waits in its terminal's close for good.
        /// Before `Held` the keeper owns nothing, so ending it ends no program.
        pub fn give(&mut self, rows: Vec<Row>, out: &[u8], fds: &[RawFd]) -> bool {
            if check_rows(&rows, out.len(), fds.len()).is_err() {
                return false;
            }
            let frame = encode(&Msg::Give { v: VERSION, rows }, out);
            let _ = self.ctl.set_read_timeout(Some(GIVE_WAIT));
            let _ = self.ctl.set_write_timeout(Some(GIVE_WAIT));
            let held = send(&self.ctl, &frame, fds).is_ok() && matches!(recv(&self.ctl, 0), Ok((Msg::Held { v: VERSION }, out, fds)) if out.is_empty() && fds.is_empty());
            if !held {
                let _ = self.ctl.shutdown(std::net::Shutdown::Both);
                if let Some(c) = self.child.as_mut() {
                    let _ = c.kill();
                }
            }
            held
        }
    }

    impl Drop for Keeper {
        /// The channel closes: a keeper that holds nothing exits. Its exit is collected off this thread.
        fn drop(&mut self) {
            let _ = self.ctl.shutdown(std::net::Shutdown::Both);
            if let Some(mut c) = self.child.take() {
                let _ = std::thread::Builder::new().name("omher-keeper-wait".into()).spawn(move || {
                    let _ = c.wait();
                });
            }
        }
    }

    /// A keeper and the rows it is to take: each a session id and its row's link id.
    pub type Armed = (Keeper, Vec<(u32, String)>);

    /// The keeper started for this update, from the install until the exit that relaunches omher.
    static READY: Mutex<Option<Armed>> = Mutex::new(None);
    /// The exit under way is the relaunch (Tauri's restart exit code).
    static RESTARTING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

    /// The install went through: the next exit, if it is the relaunch, hands these rows to `k`.
    pub fn arm(k: Keeper, rows: Vec<(u32, String)>) {
        *READY.lock().unwrap_or_else(|e| e.into_inner()) = Some((k, rows));
    }

    /// Tauri's exit request carried the restart's code.
    pub fn restart_requested() {
        RESTARTING.store(true, Ordering::SeqCst);
    }

    /// At the exit: the keeper and the rows, only when this exit is the relaunch after the install and the operating
    /// system is not ending the session. Otherwise the keeper is dropped (it exits holding nothing).
    pub fn take_armed() -> Option<Armed> {
        let armed = READY.lock().unwrap_or_else(|e| e.into_inner()).take()?;
        (RESTARTING.load(Ordering::SeqCst) && !crate::session_end::ended_by_os()).then_some(armed)
    }

    // ---- the keeper ----------------------------------------------------------------------------------------

    /// The write end of the keeper's signal pipe (`-1` until it exists).
    static SIG_FD: AtomicI32 = AtomicI32::new(-1);

    extern "C" fn on_signal(_: libc::c_int) {
        let fd = SIG_FD.load(Ordering::SeqCst);
        if fd >= 0 {
            // SAFETY: write(2) is async-signal-safe; one byte from a static
            unsafe {
                libc::write(fd, b"x".as_ptr() as *const _, 1);
            }
        }
    }

    /// The pipe a hang-up, interrupt or terminate signal writes to; its read end.
    fn signal_pipe() -> Option<OwnedFd> {
        let mut p = [0; 2];
        // SAFETY: an out-array of two descriptors
        if unsafe { libc::pipe(p.as_mut_ptr()) } != 0 {
            return None;
        }
        // SAFETY: both ends are ours; the handler only writes one byte
        unsafe {
            for fd in p {
                libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
            }
            libc::fcntl(p[1], libc::F_SETFL, libc::O_NONBLOCK);
            SIG_FD.store(p[1], Ordering::SeqCst);
            let mut sa: libc::sigaction = std::mem::zeroed();
            sa.sa_sigaction = on_signal as extern "C" fn(libc::c_int) as usize;
            for sig in [libc::SIGTERM, libc::SIGHUP, libc::SIGINT] {
                libc::sigaction(sig, &sa, std::ptr::null_mut());
            }
            libc::signal(libc::SIGPIPE, libc::SIG_IGN);
            Some(OwnedFd::from_raw_fd(p[0]))
        }
    }

    /// One held terminal.
    struct Held {
        row: Row,
        fd: OwnedFd,
        buf: Vec<u8>,
        /// its master read end of file: nothing more will come
        eof: bool,
    }

    /// The program `pid` that started at `start` no longer runs: no process has that pid, or the one that has it now
    /// started at another time or runs as another user (the pid was given to another process).
    pub fn program_gone(pid: u32, start: i64) -> bool {
        crate::program_resume::proc_info(pid).is_none_or(|p| p.start != start || p.uid != euid())
    }

    /// The process `pid` is gone (or is now another user's): the tests' look at a program they started themselves.
    #[cfg(test)]
    pub fn pid_gone(pid: u32) -> bool {
        // SAFETY: signal 0 only checks
        let failed = unsafe { libc::kill(pid as i32, 0) } != 0;
        failed && matches!(std::io::Error::last_os_error().raw_os_error(), Some(libc::ESRCH | libc::EPERM))
    }

    /// End the programs of `pids` (each a pid and its start) that still run: a hang-up to each one's process group and
    /// to it, up to 1.5 s for them to go, then a kill; each signal only while the pid is still that program.
    pub fn end_programs(pids: &[(u32, i64)]) {
        let live: Vec<(u32, i64)> = pids.iter().copied().filter(|(p, st)| *p > 1 && !program_gone(*p, *st)).collect();
        for (p, st) in &live {
            if program_gone(*p, *st) {
                continue;
            }
            crate::sessions::signal_group(Some(*p), false);
            // SAFETY: signalling a pid that was just seen to be the program
            unsafe {
                libc::kill(*p as i32, libc::SIGHUP);
            }
        }
        let until = Instant::now() + Duration::from_millis(1500);
        while Instant::now() < until && live.iter().any(|(p, st)| !program_gone(*p, *st)) {
            std::thread::sleep(Duration::from_millis(25));
        }
        for (p, st) in &live {
            if !program_gone(*p, *st) {
                crate::sessions::signal_group(Some(*p), true);
            }
        }
    }

    /// End every held program: the masters close first (the terminals hang up, and a program that ends with output
    /// nobody reads does not wait in its terminal's close), then [`end_programs`].
    fn end_all(held: &mut Vec<Held>) {
        let pids: Vec<(u32, i64)> = held.iter().filter(|h| !h.row.ended).map(|h| (h.row.pid, h.row.start)).collect();
        held.clear();
        end_programs(&pids);
    }

    /// The keeper process. Exit codes: 0 after any orderly end, 2 when started any other way than by omher.
    pub fn keeper() -> i32 {
        // nothing it inherited but its channel (fd 0) and standard output and error: a copy of anything of the old
        // omher's (a pty master above all) would otherwise stay open in it
        // SAFETY: getdtablesize has no preconditions; closing descriptors this process does not use
        unsafe {
            for fd in 3..libc::getdtablesize() {
                libc::close(fd);
            }
        }
        // its own session: nothing aimed at the old omher's process group reaches it
        // SAFETY: setsid has no preconditions
        unsafe {
            libc::setsid();
        }
        // SAFETY: fd 0 is whatever started us; checked to be a socket before it is used as one
        let ctl = unsafe {
            let mut st: libc::stat = std::mem::zeroed();
            if libc::fstat(0, &mut st) != 0 || st.st_mode & libc::S_IFMT != libc::S_IFSOCK {
                return 2;
            }
            UnixStream::from_raw_fd(0)
        };
        let Some(sig) = signal_pipe() else { return 2 };
        let Ok(home) = crate::user_home() else { return 2 };
        // before the hand-over: wait for it, or for the channel to close, a signal or the last bound
        let deadline = Instant::now() + WAIT_FOR_GIVE;
        loop {
            let mut p = [libc::pollfd { fd: ctl.as_raw_fd(), events: libc::POLLIN, revents: 0 }, libc::pollfd { fd: sig.as_raw_fd(), events: libc::POLLIN, revents: 0 }];
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return 0;
            }
            // SAFETY: two pollfds on the stack
            unsafe {
                libc::poll(p.as_mut_ptr(), 2, left.as_millis().min(60_000) as i32);
            }
            if p[1].revents != 0 {
                return 0;
            }
            if p[0].revents != 0 {
                break;
            }
        }
        let _ = ctl.set_read_timeout(Some(GIVE_WAIT));
        let _ = ctl.set_write_timeout(Some(GIVE_WAIT));
        // nothing is held until `Held` is sent: on any refusal the old omher still owns the rows and stops them
        let (rows, out, fds) = match recv(&ctl, ROWS_MAX) {
            Ok((Msg::Give { v: VERSION, rows }, out, fds)) if check_rows(&rows, out.len(), fds.len()).is_ok() => (rows, out, fds),
            _ => {
                let _ = send(&ctl, &encode(&Msg::No { v: VERSION }, &[]), &[]);
                return 0;
            }
        };
        let token = crate::program_resume::new_token();
        let setup = token.as_ref().ok_or_else(|| "no token".to_string()).and_then(|t| listen(&home, t));
        let (d, listener) = match setup {
            Ok(x) => x,
            Err(_) => {
                let _ = send(&ctl, &encode(&Msg::No { v: VERSION }, &[]), &[]);
                cleanup(&dir(&home));
                return 0;
            }
        };
        let token = token.unwrap_or_default();
        let mut held: Vec<Held> = Vec::new();
        let mut at = 0usize;
        for (row, fd) in rows.into_iter().zip(fds) {
            let n = row.out as usize;
            held.push(Held { buf: out[at..at + n].to_vec(), row, fd, eof: false });
            at += n;
        }
        if send(&ctl, &encode(&Msg::Held { v: VERSION }, &[]), &[]).is_err() {
            // the old omher did not hear it: it stops the rows itself
            cleanup(&d);
            return 0;
        }
        drop(ctl);
        hold(held, listener, sig, &token, hold_for());
        cleanup(&d);
        0
    }

    /// [`HOLD_FOR`]; a test's keeper process holds for the time it is given (`OMHER_KEEP_TEST_HOLD_MS`).
    fn hold_for() -> Duration {
        #[cfg(test)]
        if let Some(ms) = std::env::var("OMHER_KEEP_TEST_HOLD_MS").ok().and_then(|v| v.parse().ok()) {
            return Duration::from_millis(ms);
        }
        HOLD_FOR
    }

    /// The keeper's socket and token in its folder.
    fn listen(home: &Path, token: &str) -> Result<(PathBuf, UnixListener), String> {
        let d = prepare_dir(home)?;
        let listener = UnixListener::bind(d.join(SOCKET)).map_err(|e| e.to_string())?;
        std::fs::set_permissions(d.join(SOCKET), std::fs::Permissions::from_mode(0o600)).map_err(|e| e.to_string())?;
        let tmp = d.join("token.tmp");
        let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(&tmp).map_err(|e| e.to_string())?;
        f.write_all(token.as_bytes()).map_err(|e| e.to_string())?;
        drop(f);
        std::fs::rename(&tmp, d.join(TOKEN)).map_err(|e| e.to_string())?;
        Ok((d, listener))
    }

    /// After the hand-over: read every terminal into its buffer until the new omher takes them, or end them all.
    fn hold(mut held: Vec<Held>, listener: UnixListener, sig: OwnedFd, token: &str, hold_for: Duration) {
        let deadline = Instant::now() + hold_for;
        let mut chunk = vec![0u8; 16 * 1024];
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return end_all(&mut held);
            }
            let mut p = vec![libc::pollfd { fd: sig.as_raw_fd(), events: libc::POLLIN, revents: 0 }, libc::pollfd { fd: listener.as_raw_fd(), events: libc::POLLIN, revents: 0 }];
            let reading: Vec<usize> = (0..held.len()).filter(|&i| !held[i].eof && held[i].buf.len() < OUT_CAP).collect();
            p.extend(reading.iter().map(|&i| libc::pollfd { fd: held[i].fd.as_raw_fd(), events: libc::POLLIN, revents: 0 }));
            // SAFETY: a vector of pollfds that outlives the call
            unsafe {
                libc::poll(p.as_mut_ptr(), p.len() as _, left.as_millis().min(200) as i32);
            }
            if p[0].revents != 0 {
                return end_all(&mut held);
            }
            for (k, &i) in reading.iter().enumerate() {
                if p[2 + k].revents == 0 {
                    continue;
                }
                let h = &mut held[i];
                let room = (OUT_CAP - h.buf.len()).min(chunk.len());
                // SAFETY: reading into our own buffer, at most `room` bytes
                let n = unsafe { libc::read(h.fd.as_raw_fd(), chunk.as_mut_ptr() as *mut _, room) };
                match n {
                    n if n > 0 => h.buf.extend_from_slice(&chunk[..n as usize]),
                    0 => h.eof = true,
                    _ => {
                        let e = std::io::Error::last_os_error();
                        if e.kind() != std::io::ErrorKind::Interrupted && e.kind() != std::io::ErrorKind::WouldBlock {
                            h.eof = true; // EIO: the terminal side is closed
                        }
                    }
                }
            }
            for h in held.iter_mut().filter(|h| !h.row.ended) {
                if program_gone(h.row.pid, h.row.start) {
                    h.row.ended = true;
                }
            }
            if p[1].revents != 0 {
                let Ok((conn, _)) = listener.accept() else { continue };
                // another user's process is not answered at all (it cannot enter the folder; checked anyway)
                if peer_uid(&conn) != Some(euid()) {
                    continue;
                }
                let _ = conn.set_read_timeout(Some(TAKE_WAIT));
                let _ = conn.set_write_timeout(Some(TAKE_WAIT));
                match recv(&conn, 0) {
                    Ok((Msg::Take { v: VERSION, token: t }, out, _)) if out.is_empty() && same_token(&t, token) => {
                        let mut rows = Vec::with_capacity(held.len());
                        let mut out = Vec::new();
                        for h in &held {
                            let mut r = h.row.clone();
                            r.out = h.buf.len() as u32;
                            rows.push(r);
                            out.extend_from_slice(&h.buf);
                        }
                        let fds: Vec<RawFd> = held.iter().map(|h| h.fd.as_raw_fd()).collect();
                        let given = send(&conn, &encode(&Msg::Kept { v: VERSION, rows }, &out), &fds).is_ok();
                        if given && matches!(recv(&conn, 0), Ok((Msg::Got { v: VERSION }, ..))) {
                            // the new omher holds them now: let go without ending anything
                            return;
                        }
                        return end_all(&mut held);
                    }
                    // a connection that sent nothing (a look for a live keeper) is no request: nothing ends
                    Err(e) if e == NOTHING => continue,
                    // another version, a wrong token, a stop, anything else: everything ends (the new omher restores
                    // every row as before)
                    _ => {
                        let _ = send(&conn, &encode(&Msg::No { v: VERSION }, &[]), &[]);
                        return end_all(&mut held);
                    }
                }
            }
        }
    }

    // ---- the new omher's side ------------------------------------------------------------------------------

    /// One row taken back: what the page attaches.
    pub struct Taken {
        pub row: Row,
        pub fd: OwnedFd,
        pub out: Vec<u8>,
    }

    /// Rows taken back that the page has not attached yet.
    pub(super) static TAKEN: Mutex<Vec<Taken>> = Mutex::new(Vec::new());

    /// The token file: this user's regular file, no other access, at most 64 bytes, read once and removed.
    fn read_token(d: &Path) -> Option<String> {
        let p = d.join(TOKEN);
        let mut f = std::fs::OpenOptions::new().read(true).custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK).open(&p).ok()?;
        let m = f.metadata().ok()?;
        let _ = std::fs::remove_file(&p);
        if !m.is_file() || m.uid() != euid() || m.mode() & 0o077 != 0 || m.len() > 64 {
            return None;
        }
        let mut s = String::new();
        f.read_to_string(&mut s).ok()?;
        token_shape(&s).then_some(s)
    }

    /// How long the new omher waits for the run lock when a keeper's token is waiting for it: the old omher lets go of
    /// the lock only as its process ends, which can come after LaunchServices started the new one. 3 s covers that
    /// exit (it follows the relaunch at once); past it the take-back is skipped and the keeper ends the rows.
    pub const LOCK_WAIT: Duration = Duration::from_secs(3);

    /// Whether a keeper's token waits in `home`'s folder (the take-back is worth waiting for the run lock).
    pub fn token_waiting(home: &Path) -> bool {
        private_dir(&dir(home)) && std::fs::symlink_metadata(dir(home).join(TOKEN)).is_ok_and(|m| m.is_file())
    }

    /// At start-up, before the window exists: take back the terminals a keeper holds for this user, if any. Every
    /// failure leaves nothing taken (the keeper, refused or not answered, ends them) and rows restore as before.
    pub fn take_back(home: &Path) -> usize {
        let taken = take_back_from(home);
        let n = taken.len();
        if n == 0 {
            return 0;
        }
        *TAKEN.lock().unwrap_or_else(|e| e.into_inner()) = taken;
        let _ = std::thread::Builder::new().name("omher-kept-claim".into()).spawn(|| {
            std::thread::sleep(CLAIM_WAIT);
            end_unclaimed();
        });
        n
    }

    /// [`take_back`]'s exchange with the keeper: the rows taken, none on any failure.
    pub fn take_back_from(home: &Path) -> Vec<Taken> {
        let d = dir(home);
        if !private_dir(&d) {
            return Vec::new();
        }
        let Some(token) = read_token(&d) else { return Vec::new() };
        let sock = d.join(SOCKET);
        let is_socket = std::fs::symlink_metadata(&sock).is_ok_and(|m| {
            use std::os::unix::fs::FileTypeExt;
            m.file_type().is_socket() && m.uid() == euid()
        });
        if !is_socket {
            return Vec::new();
        }
        let Ok(conn) = UnixStream::connect(&sock) else { return Vec::new() };
        if peer_uid(&conn) != Some(euid()) {
            return Vec::new();
        }
        let _ = conn.set_read_timeout(Some(TAKE_WAIT));
        let _ = conn.set_write_timeout(Some(TAKE_WAIT));
        if send(&conn, &encode(&Msg::Take { v: VERSION, token }, &[]), &[]).is_err() {
            return Vec::new();
        }
        let (rows, out, fds) = match recv(&conn, ROWS_MAX) {
            Ok((Msg::Kept { v: VERSION, rows }, out, fds)) if check_rows(&rows, out.len(), fds.len()).is_ok() => (rows, out, fds),
            other => {
                // our copies of the masters close before the keeper ends the programs: a copy open anywhere keeps a
                // program that ends with unread output in its terminal's close (macOS)
                drop(other);
                let _ = send(&conn, &encode(&Msg::Stop { v: VERSION }, &[]), &[]);
                return Vec::new();
            }
        };
        if send(&conn, &encode(&Msg::Got { v: VERSION }, &[]), &[]).is_err() {
            return Vec::new();
        }
        let mut taken = Vec::with_capacity(rows.len());
        let mut at = 0usize;
        for (row, fd) in rows.into_iter().zip(fds) {
            let n = row.out as usize;
            taken.push(Taken { out: out[at..at + n].to_vec(), row, fd });
            at += n;
        }
        taken
    }

    /// The row with link id `link`, once: the page attaches it.
    pub fn claim(link: &str) -> Option<Taken> {
        let mut g = TAKEN.lock().unwrap_or_else(|e| e.into_inner());
        let at = g.iter().position(|t| t.row.link == link)?;
        Some(g.remove(at))
    }

    /// End the rows nobody attached.
    pub fn end_unclaimed() {
        let left: Vec<Taken> = std::mem::take(&mut *TAKEN.lock().unwrap_or_else(|e| e.into_inner()));
        let pids: Vec<(u32, i64)> = left.iter().filter(|t| !t.row.ended).map(|t| (t.row.pid, t.row.start)).collect();
        drop(left);
        end_programs(&pids);
    }

    // ---- a taken terminal in this omher --------------------------------------------------------------------

    /// The master side of a pseudo-terminal this omher did not open: what portable-pty's own master does, on a
    /// descriptor that came over the keeper's socket. Its writer is a plain copy of the descriptor, so dropping it
    /// types nothing into the program.
    pub struct AdoptedMaster {
        fd: OwnedFd,
    }

    impl AdoptedMaster {
        pub fn new(fd: OwnedFd) -> AdoptedMaster {
            AdoptedMaster { fd }
        }

        fn copy(&self) -> std::io::Result<std::fs::File> {
            Ok(std::fs::File::from(self.fd.try_clone()?))
        }
    }

    impl MasterPty for AdoptedMaster {
        fn resize(&self, size: PtySize) -> Result<(), anyhow::Error> {
            let ws = libc::winsize { ws_row: size.rows, ws_col: size.cols, ws_xpixel: size.pixel_width, ws_ypixel: size.pixel_height };
            // SAFETY: TIOCSWINSZ with a winsize on the stack
            if unsafe { libc::ioctl(self.fd.as_raw_fd(), libc::TIOCSWINSZ, &ws) } != 0 {
                return Err(std::io::Error::last_os_error().into());
            }
            Ok(())
        }

        fn get_size(&self) -> Result<PtySize, anyhow::Error> {
            // SAFETY: a zeroed winsize is valid; TIOCGWINSZ fills it
            let mut ws: libc::winsize = unsafe { std::mem::zeroed() };
            if unsafe { libc::ioctl(self.fd.as_raw_fd(), libc::TIOCGWINSZ, &mut ws) } != 0 {
                return Err(std::io::Error::last_os_error().into());
            }
            Ok(PtySize { rows: ws.ws_row, cols: ws.ws_col, pixel_width: ws.ws_xpixel, pixel_height: ws.ws_ypixel })
        }

        fn try_clone_reader(&self) -> Result<Box<dyn std::io::Read + Send>, anyhow::Error> {
            Ok(Box::new(PtyRead(self.copy()?)))
        }

        fn take_writer(&self) -> Result<Box<dyn std::io::Write + Send>, anyhow::Error> {
            Ok(Box::new(self.copy()?))
        }

        fn process_group_leader(&self) -> Option<libc::pid_t> {
            // SAFETY: tcgetpgrp on a pty master we hold
            match unsafe { libc::tcgetpgrp(self.fd.as_raw_fd()) } {
                p if p > 0 => Some(p),
                _ => None,
            }
        }

        fn as_raw_fd(&self) -> Option<RawFd> {
            Some(self.fd.as_raw_fd())
        }

        fn tty_name(&self) -> Option<PathBuf> {
            None
        }
    }

    /// A master read that ends at EIO (the terminal side closed), as portable-pty's own does.
    struct PtyRead(std::fs::File);

    impl std::io::Read for PtyRead {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            match self.0.read(buf) {
                Err(e) if e.raw_os_error() == Some(libc::EIO) => Ok(0),
                x => x,
            }
        }
    }

    /// Stop by pid: what a session's killer does for a program this omher did not start (a hang-up; the session's
    /// stop then kills its group), only while the pid is still that program (its start).
    #[derive(Debug, Clone)]
    pub struct PidKiller(pub u32, pub i64);

    impl ChildKiller for PidKiller {
        fn kill(&mut self) -> std::io::Result<()> {
            if self.0 > 1 && !program_gone(self.0, self.1) {
                // SAFETY: signalling a pid that was just seen alive
                unsafe {
                    libc::kill(self.0 as i32, libc::SIGHUP);
                }
            }
            Ok(())
        }

        fn clone_killer(&self) -> Box<dyn ChildKiller + Send + Sync> {
            Box::new(self.clone())
        }
    }

    /// The executable a keeper starts from: this process's own.
    pub fn this_exe() -> Option<PathBuf> {
        std::env::current_exe().ok()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The `i`th of many distinct link ids.
    pub(crate) fn link(i: usize) -> String {
        const B32: &[u8] = b"abcdefghijklmnopqrstuvwxyz234567";
        (0..10).map(|k| B32[(i >> (5 * k)) & 31] as char).collect()
    }

    fn row(link: &str, out: u32) -> Row {
        Row { link: link.into(), pid: 4242, start: 1, cols: 80, rows: 24, env: vec![], shell: None, resume: None, out, ended: false }
    }

    #[test]
    fn a_frame_round_trips_with_its_output() {
        let msg = Msg::Give { v: VERSION, rows: vec![row("abcdefgh23", 3)] };
        let f = encode(&msg, b"hey");
        let head: [u8; 8] = f[..8].try_into().unwrap();
        let (back, out) = decode_rest(head, &mut &f[8..]).unwrap();
        assert_eq!((back, out), (msg, b"hey".to_vec()));
    }

    #[test]
    fn a_frame_out_of_shape_is_refused() {
        let f = encode(&Msg::Got { v: VERSION }, &[]);
        let mut bad: [u8; 8] = f[..8].try_into().unwrap();
        bad[0] = b'X';
        assert!(decode_rest(bad, &mut &f[8..]).is_err(), "another magic");
        let mut big = [0u8; 8];
        big[..4].copy_from_slice(MAGIC);
        big[4..].copy_from_slice(&((JSON_MAX + 1) as u32).to_be_bytes());
        assert!(decode_rest(big, &mut &[][..]).is_err(), "a body over the bound");
        let mut huge = encode(&Msg::Got { v: VERSION }, &[]);
        let at = huge.len() - 4;
        huge[at..].copy_from_slice(&((OUT_CAP * ROWS_MAX + 1) as u32).to_be_bytes());
        let head: [u8; 8] = huge[..8].try_into().unwrap();
        assert!(decode_rest(head, &mut &huge[8..]).is_err(), "output over the bound");
        let json = br#"{"m":"take","v":1}"#;
        let mut f = MAGIC.to_vec();
        f.extend_from_slice(&(json.len() as u32).to_be_bytes());
        f.extend_from_slice(json);
        f.extend_from_slice(&0u32.to_be_bytes());
        let head: [u8; 8] = f[..8].try_into().unwrap();
        assert!(decode_rest(head, &mut &f[8..]).is_err(), "a message without its fields");
        let short = encode(&Msg::Got { v: VERSION }, &[]);
        let head: [u8; 8] = short[..8].try_into().unwrap();
        assert!(decode_rest(head, &mut &short[8..short.len() - 2]).is_err(), "a frame cut short");
    }

    #[test]
    fn a_row_with_unknown_fields_is_not_a_row() {
        let json = br#"{"m":"kept","v":1,"rows":[{"link":"abcdefgh23","pid":9,"start":1,"cols":80,"rows":24,"env":[],"shell":null,"resume":null,"out":0,"ended":false,"cmd":"rm"}]}"#;
        assert!(serde_json::from_slice::<Msg>(json).is_err());
    }

    #[test]
    fn every_message_names_its_version() {
        for (m, wire) in [(Msg::Held { v: 7 }, r#"{"m":"held","v":7}"#), (Msg::Stop { v: 7 }, r#"{"m":"stop","v":7}"#), (Msg::No { v: 7 }, r#"{"m":"no","v":7}"#), (Msg::Take { v: 7, token: "t".into() }, r#"{"m":"take","v":7,"token":"t"}"#)] {
            assert_eq!(serde_json::to_string(&m).unwrap(), wire);
        }
        // the wire names are part of the protocol: a rename is a version change
        assert_eq!(serde_json::to_string(&Msg::Got { v: 1 }).unwrap(), r#"{"m":"got","v":1}"#);
        assert_eq!(VERSION, 3);
    }

    #[test]
    fn rows_are_checked_before_anything_is_held() {
        assert!(check_rows(&[row("abcdefgh23", 2), row("bcdefgh234", 1)], 3, 2).is_ok());
        assert!(check_rows(&[], 0, 0).is_err(), "nothing to keep");
        assert!(check_rows(&[row("abcdefgh23", 0)], 0, 2).is_err(), "a descriptor per row");
        assert!(check_rows(&[row("abcdefgh23", 0), row("abcdefgh23", 0)], 0, 2).is_err(), "a link twice");
        assert!(check_rows(&[row("ABCDEFGH23", 0)], 0, 1).is_err(), "not a link id");
        assert!(check_rows(&[row("abcdefgh23", 2)], 3, 1).is_err(), "output that does not add up");
        assert!(check_rows(&[row("abcdefgh23", OUT_CAP as u32 + 1)], OUT_CAP + 1, 1).is_err(), "over the cap");
        let mut r = row("abcdefgh23", 0);
        r.pid = 1;
        assert!(check_rows(&[r.clone()], 0, 1).is_err(), "init is never a program");
        r.pid = 99;
        r.start = 0;
        assert!(check_rows(&[r.clone()], 0, 1).is_err(), "a program whose start is not known");
        r.start = 1;
        r.cols = 5000;
        assert!(check_rows(&[r.clone()], 0, 1).is_err(), "a size the pty does not take");
        r.cols = 80;
        r.env = vec![("lower".into(), "x".into())];
        assert!(check_rows(&[r.clone()], 0, 1).is_err(), "a variable name");
        r.env = vec![("CLAUDE_CONFIG_DIR".into(), "/h/.omher/accounts/claude/a".into())];
        assert!(check_rows(&[r.clone()], 0, 1).is_ok());
        r.resume = Some(ResumeOf { token: "a".repeat(32), key: "other0000z".into(), run: 1 });
        assert!(check_rows(&[r.clone()], 0, 1).is_err(), "a record under another row's key");
        r.resume = Some(ResumeOf { token: "a".repeat(32), key: "abcdefgh23".into(), run: 1 });
        assert!(check_rows(&[r.clone()], 0, 1).is_ok());
        let many: Vec<Row> = (0..ROWS_MAX + 1).map(|i| row(&link(i), 0)).collect();
        assert!(check_rows(&many, 0, many.len()).is_err(), "more rows than one message carries");
    }

    #[test]
    fn tokens_are_compared_whole() {
        let t = "a".repeat(32);
        assert!(same_token(&t, &t.clone()));
        assert!(!same_token(&t, &"b".repeat(32)));
        assert!(!same_token(&t, &"a".repeat(31)));
        assert!(token_shape(&crate::program_resume::new_token().unwrap()));
        assert!(!token_shape("../../etc/passwd/aaaaaaaaaaaaaaaa"));
    }

    #[test]
    fn the_keeper_runs_only_on_its_exact_argument() {
        use std::ffi::OsString;
        assert_eq!(keeper_main(&[OsString::from("omher")]), None);
        assert_eq!(keeper_main(&[OsString::from("omher"), OsString::from("--terminal-keeper=1")]), None);
        assert_eq!(keeper_main(&[OsString::from("omher"), OsString::from(KEEPER_FLAG), OsString::from("x")]), None);
        assert_eq!(supported(), cfg!(target_os = "macos"));
    }

    #[test]
    fn the_page_learns_only_link_ids() {
        assert_eq!(page_script(), "window.__OMHER_KEPT__ = [];");
    }
}

/// The hand-over and hand-back with real pseudo-terminals and a real keeper process: this test binary started again
/// with only [`real::keeper_process`] selected, which then runs as the keeper.
#[cfg(all(test, target_os = "macos"))]
mod real {
    use super::*;
    use crate::sessions::{Output, Sessions};
    use std::ffi::OsString;
    use std::os::unix::net::UnixStream;
    use std::path::{Path, PathBuf};
    use std::process::Command;
    use std::sync::atomic::{AtomicU32, Ordering};
    use std::sync::{Arc, Mutex};
    use std::time::{Duration, Instant};

    /// Not a check of its own: the process tests start this test binary with only this test selected and
    /// `OMHER_KEEP_TEST_CHILD` set, and it then runs as the keeper process (`omher --terminal-keeper`). Without the
    /// variable it returns at once.
    #[test]
    fn keeper_process() {
        if std::env::var_os("OMHER_KEEP_TEST_CHILD").is_none() {
            return;
        }
        std::process::exit(keeper());
    }

    /// A home folder of the test's own (short: the socket's path must fit 104 bytes).
    fn home() -> PathBuf {
        static N: AtomicU32 = AtomicU32::new(0);
        let h = PathBuf::from(format!("/tmp/omk-{}-{}", std::process::id(), N.fetch_add(1, Ordering::SeqCst)));
        let _ = std::fs::remove_dir_all(&h);
        std::fs::create_dir_all(&h).unwrap();
        h
    }

    fn keeper_cmd(home: &Path, hold_ms: u64) -> Command {
        let mut c = Command::new(std::env::current_exe().unwrap());
        c.args(["--exact", "keep::real::keeper_process", "--test-threads=1"]);
        c.env_clear().env("HOME", home).env("OMHER_KEEP_TEST_CHILD", "1").env("OMHER_KEEP_TEST_HOLD_MS", hold_ms.to_string());
        c
    }

    #[derive(Default)]
    struct Seen {
        bytes: Mutex<Vec<u8>>,
        exit: Mutex<Option<Option<u32>>>,
    }

    fn sink(seen: &Arc<Seen>) -> impl FnMut(Output) + Send + 'static {
        let seen = seen.clone();
        move |o| match o {
            Output::Data(b) => seen.bytes.lock().unwrap().extend_from_slice(&b),
            Output::Exit(c) => *seen.exit.lock().unwrap() = Some(c),
        }
    }

    /// A program that prints `n1`, `n2`, … every 20 ms and its terminal's size on SIGWINCH.
    const COUNTER: &str = "trap 'echo size:$(stty size)' WINCH; i=0; while :; do i=$((i+1)); echo n$i; sleep 0.02; done";

    /// [`COUNTER`] that also writes each number to `file`, so a test can wait on how far the program got while no page
    /// reads it (held, kept): a deadline on that, never a fixed sleep, whatever the machine's speed.
    fn counter_into(file: &Path) -> String {
        format!("trap 'echo size:$(stty size)' WINCH; i=0; while :; do i=$((i+1)); echo n$i; echo $i > '{}'; sleep 0.02; done", file.display())
    }

    /// The last number [`counter_into`] wrote (0 before the first).
    fn counted(file: &Path) -> u64 {
        std::fs::read_to_string(file).ok().and_then(|s| s.trim().parse().ok()).unwrap_or(0)
    }

    /// The bound of every wait on a condition here: generous, since a wait ends as soon as its condition holds; only a
    /// condition that never comes takes it (CI's macOS runners are several times slower than a desk machine).
    const WAIT: Duration = Duration::from_secs(30);

    fn start(s: &Sessions, script: &str, seen: &Arc<Seen>) -> u32 {
        let argv = vec![OsString::from("/bin/sh"), OsString::from("-c"), OsString::from(script)];
        s.spawn(argv, Path::new("/tmp"), None, &[], 80, 24, sink(seen)).unwrap()
    }

    fn until(limit: Duration, mut ok: impl FnMut() -> bool) -> bool {
        let end = Instant::now() + limit;
        while Instant::now() < end {
            if ok() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        ok()
    }

    /// The counter's numbers in what was printed, in order.
    fn numbers(b: &[u8]) -> Vec<u64> {
        let text = String::from_utf8_lossy(b);
        text.split(['\r', '\n']).filter_map(|l| l.strip_prefix('n')).filter_map(|n| n.parse().ok()).collect()
    }

    fn consecutive(n: &[u64]) -> bool {
        !n.is_empty() && n[0] == 1 && n.windows(2).all(|w| w[1] == w[0] + 1)
    }

    /// A program of a session: alive and the pid the session holds.
    fn pid_of(s: &Sessions, id: u32) -> u32 {
        s.program_pid(id).unwrap()
    }

    /// The terminal device a descriptor is open on.
    fn device(fd: std::os::fd::RawFd) -> Option<libc::dev_t> {
        // SAFETY: fstat into a zeroed stat on the stack
        let mut st: libc::stat = unsafe { std::mem::zeroed() };
        (unsafe { libc::fstat(fd, &mut st) } == 0 && st.st_mode & libc::S_IFMT == libc::S_IFCHR).then_some(st.st_rdev)
    }

    /// What the old omher's exit does to the masters it handed over: this process closes every copy it still has of
    /// those terminals (the forgotten session's master and its writer's copy, which an exiting omher closes with its
    /// process). The test process stands in for the old omher but goes on running, and a copy left open would keep each
    /// terminal open: on macOS a program that ends with output nobody read then waits in the terminal's close for as
    /// long as any copy is open, which no product path allows (the old omher has exited before the keeper ends anything).
    fn exit_like_the_old_omher(devices: &[libc::dev_t]) {
        // SAFETY: getdtablesize has no preconditions
        let top = unsafe { libc::getdtablesize() };
        for fd in 3..top {
            if device(fd).is_some_and(|d| devices.contains(&d)) {
                // SAFETY: a copy owned by a forgotten session that nothing in this process will touch again
                unsafe {
                    libc::close(fd);
                }
            }
        }
    }

    /// Up to the keeper holding `rows` of `old`'s sessions (each a session id and a link id): hold, start the keeper
    /// process, hand over, and let go of this process's copies as the old omher's exit does.
    fn handed(old: &Sessions, home: &Path, hold_ms: u64, rows: &[(u32, String)]) -> Keeper {
        let ids: Vec<u32> = rows.iter().map(|r| r.0).collect();
        let devices: Vec<libc::dev_t> = ids.iter().filter_map(|id| old.master_of(*id).and_then(|(fd, _)| device(fd))).collect();
        assert_eq!(devices.len(), ids.len());
        assert_eq!(old.hold(&ids, Duration::from_millis(100)), ids);
        let mut k = Keeper::run(keeper_cmd(home, hold_ms)).unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(old.hand_over(&mut k, rows), rows.len(), "the keeper took them");
        exit_like_the_old_omher(&devices);
        k
    }

    fn keeper_gone(k: &mut Keeper, limit: Duration) -> bool {
        until(limit, || matches!(k.child().try_wait(), Ok(Some(_))))
    }

    #[test]
    fn a_kept_program_keeps_running_with_its_pid_and_its_output_in_order() {
        let home = home();
        let file = home.join("count");
        let began = Instant::now();
        let old = Sessions::new();
        let (a, c) = (Arc::new(Seen::default()), Arc::new(Seen::default()));
        let id = start(&old, &counter_into(&file), &a);
        // a second row: `cat` ends at a Ctrl+D, which a pty writer's drop would type
        let cat = start(&old, "exec /bin/cat", &c);
        assert!(until(WAIT, || numbers(&a.bytes.lock().unwrap()).len() >= 5));
        let (pid, cat_pid) = (pid_of(&old, id), pid_of(&old, cat));
        let mut k = handed(&old, &home, 30_000, &[(id, "abcdefgh23".into()), (cat, "bcdefgh234".into())]);
        assert_eq!(old.count(), 0, "the old omher let go of both");
        let shown_before = a.bytes.lock().unwrap().len();
        let shown_last = numbers(&a.bytes.lock().unwrap()).last().copied().unwrap_or(0);
        // the program goes on printing while the keeper holds it: five lines more than the old page saw
        assert!(until(WAIT, || counted(&file) >= shown_last + 5), "kept, it printed on: page saw n{shown_last}, the program wrote {} after {:?}", counted(&file), began.elapsed());
        let at_take_back = counted(&file);
        assert_eq!(a.bytes.lock().unwrap().len(), shown_before, "nothing reached the old page after the hold");
        assert!(!pid_gone(pid) && !pid_gone(cat_pid));
        let mut taken = take_back_from(&home);
        assert_eq!(taken.len(), 2);
        assert!(keeper_gone(&mut k, WAIT), "the keeper exits once taken");
        assert!(!dir(&home).exists(), "its folder goes with it");
        let t_cat = taken.pop().unwrap();
        let t = taken.pop().unwrap();
        assert_eq!((t.row.pid, t_cat.row.pid), (pid, cat_pid), "the same programs");
        let kept_out = numbers(&t.out);
        let new = Sessions::new();
        let (b, d) = (Arc::new(Seen::default()), Arc::new(Seen::default()));
        let nid = new.adopt(t, None, sink(&b)).unwrap();
        let ncat = new.adopt(t_cat, None, sink(&d)).unwrap();
        assert_eq!((new.program_pid(nid), new.program_pid(ncat)), (Some(pid), Some(cat_pid)));
        // the new page gets everything printed while kept (through the keeper's buffer or still in the terminal) and
        // then what the program prints after the hand-back: five lines past where it was at the take-back
        let seen = || {
            let mut all = a.bytes.lock().unwrap().clone();
            all.extend_from_slice(&b.bytes.lock().unwrap());
            numbers(&all)
        };
        let reached = until(WAIT, || seen().last().is_some_and(|l| *l >= at_take_back + 5));
        let n = seen();
        let how = format!(
            "old page n1..n{shown_last}; keeper's buffer {} numbers ({:?}..{:?}); written n{at_take_back} at the take-back, now n{}; the pages saw {} numbers ending at {:?}; {:?} since the start",
            kept_out.len(),
            kept_out.first(),
            kept_out.last(),
            counted(&file),
            n.len(),
            n.last(),
            began.elapsed()
        );
        assert!(reached, "it kept counting after the hand-back: {how}");
        // in order across both pages and the keeper: nothing lost, nothing twice
        assert!(consecutive(&n), "the count runs on without a gap or a repeat: {how}; numbers {n:?}");
        // input reaches the kept `cat`, which did not get a Ctrl+D: it answers
        new.write(ncat, b"still here\n").unwrap();
        assert!(until(WAIT, || String::from_utf8_lossy(&d.bytes.lock().unwrap()).matches("still here").count() >= 2), "cat echoed the line back");
        // the terminal can still be resized: the program is told
        new.resize(nid, 100, 30).unwrap();
        assert!(until(WAIT, || String::from_utf8_lossy(&b.bytes.lock().unwrap()).contains("size:30 100")), "the resize reached the program");
        // its end is noticed, without a code
        // SAFETY: ending the test's own child
        unsafe {
            libc::kill(pid as i32, libc::SIGTERM);
        }
        assert!(until(WAIT, || b.exit.lock().unwrap().is_some()), "the end was seen");
        assert_eq!(*b.exit.lock().unwrap(), Some(None));
        // close stops a kept program as any other
        new.close(ncat);
        assert!(until(WAIT, || pid_gone(cat_pid)));
        let _ = std::fs::remove_dir_all(&home);
    }

    /// A master taken over reads the terminal's foreground process group and size as portable-pty's own does (the
    /// foreground probe of fg.rs, resize).
    #[test]
    fn an_adopted_master_reads_the_foreground_and_the_size() {
        use portable_pty::{MasterPty, PtySize};
        use std::os::fd::BorrowedFd;
        let s = Sessions::new();
        let a = Arc::new(Seen::default());
        let id = start(&s, "sleep 5", &a);
        assert!(until(WAIT, || s.master_of(id).is_some_and(|(_, fg)| fg.is_some())));
        let (raw, fg) = s.master_of(id).unwrap();
        // SAFETY: the session holds the master open for the whole test
        let adopted = AdoptedMaster::new(unsafe { BorrowedFd::borrow_raw(raw) }.try_clone_to_owned().unwrap());
        assert_eq!(adopted.process_group_leader(), fg);
        adopted.resize(PtySize { rows: 30, cols: 100, pixel_width: 0, pixel_height: 0 }).unwrap();
        assert_eq!((adopted.get_size().unwrap().cols, adopted.get_size().unwrap().rows), (100, 30));
        s.close(id);
    }

    #[test]
    fn a_hold_called_off_gives_the_page_everything_in_order() {
        let old = Sessions::new();
        let a = Arc::new(Seen::default());
        let id = start(&old, COUNTER, &a);
        assert!(until(WAIT, || numbers(&a.bytes.lock().unwrap()).len() >= 3));
        assert_eq!(old.hold(&[id], Duration::from_millis(100)), vec![id]);
        let held_at = numbers(&a.bytes.lock().unwrap()).len();
        std::thread::sleep(Duration::from_millis(400));
        assert_eq!(numbers(&a.bytes.lock().unwrap()).len(), held_at, "held");
        old.unhold(&[id]);
        assert!(until(WAIT, || numbers(&a.bytes.lock().unwrap()).len() > held_at + 10));
        assert!(consecutive(&numbers(&a.bytes.lock().unwrap())));
        old.close(id);
    }

    #[test]
    fn a_program_that_ends_while_held_hands_on_its_last_output_and_then_its_exit() {
        let old = Sessions::new();
        let a = Arc::new(Seen::default());
        let id = start(&old, "echo ready; read x; echo last; exit 3", &a);
        assert!(until(WAIT, || String::from_utf8_lossy(&a.bytes.lock().unwrap()).contains("ready")));
        assert_eq!(old.hold(&[id], Duration::from_millis(100)), vec![id]);
        old.write(id, b"\r").unwrap();
        assert!(until(WAIT, || old.program_pid(id).is_none()), "the program ended");
        std::thread::sleep(Duration::from_millis(300));
        assert_eq!(*a.exit.lock().unwrap(), None, "its exit waits for its output");
        old.unhold(&[id]);
        assert!(until(WAIT, || a.exit.lock().unwrap().is_some()));
        assert_eq!(*a.exit.lock().unwrap(), Some(Some(3)));
        assert!(String::from_utf8_lossy(&a.bytes.lock().unwrap()).contains("last"), "all of its output came before its exit");
        old.close(id);
    }

    #[test]
    fn a_keeper_that_does_not_answer_leaves_the_rows_with_omher() {
        let old = Sessions::new();
        let a = Arc::new(Seen::default());
        let id = start(&old, COUNTER, &a);
        assert!(until(WAIT, || !numbers(&a.bytes.lock().unwrap()).is_empty()));
        // a keeper that never reads its channel (it hung)
        let mut silent = Command::new("/bin/sleep");
        silent.arg("30");
        let mut k = Keeper::run(silent).unwrap();
        old.hold(&[id], Duration::from_millis(100));
        let began = Instant::now();
        assert_eq!(old.hand_over(&mut k, &[(id, "abcdefgh23".into())]), 0);
        assert!(began.elapsed() >= GIVE_WAIT, "it waited for the answer");
        assert!(keeper_gone(&mut k, WAIT), "the keeper that did not answer was ended");
        assert_eq!(old.count(), 1, "omher still holds the row, so its quit stops it as before");
        let pid = pid_of(&old, id);
        old.close_all();
        assert!(until(WAIT, || pid_gone(pid)), "the program ended, its terminal closed");
    }

    #[test]
    fn a_keeper_that_gets_nothing_exits_holding_nothing() {
        let home = home();
        let mut k = Keeper::run(keeper_cmd(&home, 30_000)).unwrap();
        std::thread::sleep(Duration::from_millis(300));
        let mut child = k.take_child().unwrap();
        drop(k);
        assert!(until(WAIT, || matches!(child.try_wait(), Ok(Some(_)))), "its channel closed: it exits");
        assert!(!dir(&home).exists(), "it made nothing");
        let _ = std::fs::remove_dir_all(&home);
    }

    /// Each way the keeper must end what it holds and exit: its time passes, the hand-back fails, a stop, a wrong token,
    /// another version, a signal of the session's end; and its time passing for a program that prints faster than
    /// anyone reads (`flood`: its 1 MiB fills and the terminal's own buffer after it, so it is always ended with
    /// output nobody read, the case where any copy of its master left open would keep it in its terminal's close).
    #[test]
    fn a_keeper_never_leaves_a_program_behind() {
        let cases: [(&str, u64); 7] = [("time", 1500), ("flood", 1500), ("dropped", 30_000), ("stop", 30_000), ("token", 30_000), ("version", 30_000), ("signal", 30_000)];
        for (case, hold_ms) in cases {
            let home = home();
            let old = Sessions::new();
            let a = Arc::new(Seen::default());
            let id = start(&old, if case == "flood" { "exec /usr/bin/yes" } else { COUNTER }, &a);
            assert!(until(WAIT, || !a.bytes.lock().unwrap().is_empty()));
            let pid = pid_of(&old, id);
            let mut k = handed(&old, &home, hold_ms, &[(id, "abcdefgh23".into())]);
            let sock = dir(&home).join(SOCKET);
            let token = std::fs::read_to_string(dir(&home).join(TOKEN)).unwrap();
            let ask = |m: Msg| {
                let c = UnixStream::connect(&sock).unwrap();
                c.set_read_timeout(Some(WAIT)).unwrap();
                assert_eq!(peer_uid(&c), Some(unsafe { libc::geteuid() }), "the keeper runs as this user");
                send(&c, &encode(&m, &[]), &[]).unwrap();
                c
            };
            match case {
                "time" | "flood" => {}
                "dropped" => {
                    // takes the rows and goes away without confirming
                    let c = ask(Msg::Take { v: VERSION, token: token.clone() });
                    let (m, _, fds) = recv(&c, ROWS_MAX).unwrap();
                    assert!(matches!(m, Msg::Kept { .. }) && fds.len() == 1);
                    drop((c, fds));
                }
                "stop" => drop(ask(Msg::Stop { v: VERSION })),
                "token" => {
                    let c = ask(Msg::Take { v: VERSION, token: "x".repeat(32) });
                    assert!(matches!(recv(&c, 0), Ok((Msg::No { .. }, ..))));
                }
                "version" => {
                    let c = ask(Msg::Take { v: VERSION + 1, token: token.clone() });
                    assert!(matches!(recv(&c, 0), Ok((Msg::No { .. }, ..))));
                }
                "signal" => {
                    // SAFETY: the test's own child
                    unsafe {
                        libc::kill(k.child().id() as i32, libc::SIGTERM);
                    }
                }
                _ => unreachable!(),
            }
            assert!(until(WAIT, || pid_gone(pid)), "{case}: the program was ended");
            assert!(keeper_gone(&mut k, WAIT), "{case}: the keeper exited");
            assert!(!dir(&home).exists(), "{case}: its folder is gone");
            assert!(take_back_from(&home).is_empty(), "{case}: nothing to take");
            let _ = std::fs::remove_dir_all(&home);
        }
    }

    #[test]
    fn the_new_omher_takes_nothing_from_a_folder_or_token_it_cannot_trust() {
        use std::os::unix::fs::PermissionsExt;
        let home = home();
        let d = dir(&home);
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(d.join(TOKEN), "a".repeat(32)).unwrap();
        // another's access to the folder
        std::fs::set_permissions(&d, std::fs::Permissions::from_mode(0o755)).unwrap();
        assert!(take_back_from(&home).is_empty());
        assert!(d.join(TOKEN).exists(), "an untrusted folder is not touched");
        // a private folder, but a token anyone can read: refused, and gone (it is spent)
        std::fs::set_permissions(&d, std::fs::Permissions::from_mode(0o700)).unwrap();
        std::fs::set_permissions(d.join(TOKEN), std::fs::Permissions::from_mode(0o644)).unwrap();
        assert!(take_back_from(&home).is_empty());
        assert!(!d.join(TOKEN).exists());
        // a token that is a link
        std::os::unix::fs::symlink("/etc/hosts", d.join(TOKEN)).unwrap();
        assert!(take_back_from(&home).is_empty());
        // a folder that is a link
        std::fs::remove_dir_all(&d).unwrap();
        let elsewhere = home.join("elsewhere");
        std::fs::create_dir_all(&elsewhere).unwrap();
        std::fs::set_permissions(&elsewhere, std::fs::Permissions::from_mode(0o700)).unwrap();
        std::os::unix::fs::symlink(&elsewhere, &d).unwrap();
        assert!(take_back_from(&home).is_empty());
        assert!(prepare_dir(&home).is_err(), "nor does a keeper use it");
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn a_second_keeper_is_not_started_beside_a_live_one() {
        let home = home();
        let old = Sessions::new();
        let a = Arc::new(Seen::default());
        let id = start(&old, COUNTER, &a);
        assert!(until(WAIT, || !numbers(&a.bytes.lock().unwrap()).is_empty()));
        let pid = pid_of(&old, id);
        let mut k = handed(&old, &home, 30_000, &[(id, "abcdefgh23".into())]);
        assert!(keeper_alive(&home));
        assert!(Keeper::start(Path::new("/bin/false"), &home).is_err());
        drop(UnixStream::connect(dir(&home).join(SOCKET)).map(|c| send(&c, &encode(&Msg::Stop { v: VERSION }, &[]), &[])));
        assert!(until(WAIT, || pid_gone(pid)));
        assert!(keeper_gone(&mut k, WAIT));
        let _ = std::fs::remove_dir_all(&home);
    }

    /// Review K1: a row whose program printed 2 MiB while held crosses with exactly 1 MiB held (no more: the check
    /// would refuse it; no less: the rule says 1 MiB), the rest waits in the program, and nothing is lost on the way.
    #[test]
    fn a_row_that_printed_two_mib_while_held_crosses_with_exactly_one() {
        const TWO: usize = 2 * 1024 * 1024;
        let home = home();
        let old = Sessions::new();
        let a = Arc::new(Seen::default());
        // prints `go` and waits for a line, then prints 2 MiB of `x` and waits
        let id = start(&old, "stty -echo; echo go; read _; head -c 2097152 /dev/zero | tr '\\0' x; sleep 30", &a);
        assert!(until(WAIT, || String::from_utf8_lossy(&a.bytes.lock().unwrap()).contains("go")));
        assert_eq!(old.hold(&[id], Duration::from_millis(100)), vec![id]);
        old.write(id, b"\n").unwrap();
        // held up to the cap (the program then waits), however long a slow machine takes to print it
        assert!(until(WAIT, || old.held_len(id) == Some(OUT_CAP)), "held {:?} of {OUT_CAP}", old.held_len(id));
        let mut k = handed(&old, &home, 30_000, &[(id, "abcdefgh23".into())]);
        let mut taken = take_back_from(&home);
        assert!(keeper_gone(&mut k, WAIT));
        assert_eq!(taken.len(), 1);
        assert_eq!(taken[0].out.len(), OUT_CAP, "exactly the cap crossed");
        let xs = |b: &[u8]| b.iter().filter(|c| **c == b'x').count();
        let before = xs(&a.bytes.lock().unwrap());
        let new = Sessions::new();
        let b = Arc::new(Seen::default());
        let nid = new.adopt(taken.pop().unwrap(), None, sink(&b)).unwrap();
        assert!(until(WAIT, || before + xs(&b.bytes.lock().unwrap()) == TWO), "all 2 MiB arrived, once");
        new.close(nid);
        let _ = std::fs::remove_dir_all(&home);
    }

    /// Review K1: a row that cannot cross (here a link id out of shape) is left out and stays with the old omher, whose
    /// quit stops it as before; the others still cross.
    #[test]
    fn a_row_that_cannot_cross_leaves_only_itself_out() {
        let home = home();
        let old = Sessions::new();
        let (a, c) = (Arc::new(Seen::default()), Arc::new(Seen::default()));
        let good = start(&old, COUNTER, &a);
        let bad = start(&old, COUNTER, &c);
        assert!(until(WAIT, || !a.bytes.lock().unwrap().is_empty() && !c.bytes.lock().unwrap().is_empty()));
        let bad_pid = pid_of(&old, bad);
        let devices: Vec<libc::dev_t> = [good].iter().filter_map(|id| old.master_of(*id).and_then(|(fd, _)| device(fd))).collect();
        old.hold(&[good, bad], Duration::from_millis(100));
        let mut k = Keeper::run(keeper_cmd(&home, 30_000)).unwrap();
        std::thread::sleep(Duration::from_millis(200));
        assert_eq!(old.hand_over(&mut k, &[(good, "abcdefgh23".into()), (bad, "NOT-A-LINK".into())]), 1);
        exit_like_the_old_omher(&devices);
        assert_eq!(old.count(), 1, "the row left out stays with the old omher");
        assert_eq!(take_back_from(&home).len(), 1);
        assert!(keeper_gone(&mut k, WAIT));
        old.close_all();
        assert!(until(WAIT, || pid_gone(bad_pid)), "and is stopped as at a quit");
        let _ = std::fs::remove_dir_all(&home);
    }

    /// Review K3: a connection that closes without sending anything (another omher's look for a live keeper) ends
    /// nothing; the terminals are still there to take.
    #[test]
    fn a_look_for_a_live_keeper_ends_nothing() {
        let home = home();
        let old = Sessions::new();
        let a = Arc::new(Seen::default());
        let id = start(&old, COUNTER, &a);
        assert!(until(WAIT, || !a.bytes.lock().unwrap().is_empty()));
        let pid = pid_of(&old, id);
        let mut k = handed(&old, &home, 30_000, &[(id, "abcdefgh23".into())]);
        assert!(keeper_alive(&home));
        std::thread::sleep(Duration::from_millis(500));
        assert!(!pid_gone(pid), "the look ended nothing");
        let taken = take_back_from(&home);
        assert_eq!(taken.len(), 1, "and the terminal is still there to take");
        assert!(keeper_gone(&mut k, WAIT));
        drop(taken);
        // SAFETY: the test's own child
        unsafe {
            libc::kill(pid as i32, libc::SIGKILL);
        }
        let _ = std::fs::remove_dir_all(&home);
    }

    /// Review K2: a pid whose process is not the program any more (its start differs) is never signalled, never read
    /// as the program alive, and never stopped through a kept session's killer.
    #[test]
    fn a_pid_that_is_another_process_now_is_never_signalled() {
        let mut other = Command::new("/bin/sleep").arg("30").spawn().unwrap();
        let pid = other.id();
        let start = crate::program_resume::proc_info(pid).unwrap().start;
        assert!(!program_gone(pid, start));
        assert!(program_gone(pid, start + 1), "another start: not the program");
        end_programs(&[(pid, start + 1)]);
        let mut k = PidKiller(pid, start + 1);
        let _ = portable_pty::ChildKiller::kill(&mut k);
        std::thread::sleep(Duration::from_millis(300));
        assert!(matches!(other.try_wait(), Ok(None)), "nothing was signalled");
        end_programs(&[(pid, start)]);
        assert!(until(WAIT, || matches!(other.try_wait(), Ok(Some(_)))), "its own start: ended");
    }

    /// Hardening (review N-K2): the keeper keeps no descriptor it inherited beyond its channel, so nothing of the old
    /// omher stays open in it.
    #[test]
    fn the_keeper_keeps_no_inherited_descriptor() {
        use std::os::fd::AsRawFd;
        let home = home();
        let marker = home.join("inherited-marker");
        let f = std::fs::File::create(&marker).unwrap();
        // left inheritable on purpose (std opens with close-on-exec)
        // SAFETY: clearing a flag on our own descriptor
        unsafe {
            libc::fcntl(f.as_raw_fd(), libc::F_SETFD, 0);
        }
        let mut k = Keeper::run(keeper_cmd(&home, 30_000)).unwrap();
        drop(f);
        let pid = k.child().id();
        // the keeper closes what it inherited as it starts: read its descriptors until that shows (a slow machine starts
        // it later), within the generous bound
        let look = || String::from_utf8_lossy(&Command::new("/usr/sbin/lsof").args(["-n", "-P", "-p", &pid.to_string(), "-Fn"]).output().unwrap().stdout).into_owned();
        let closed = until(WAIT, || {
            let open = look();
            open.lines().any(|l| l.starts_with('p')) && !open.contains("inherited-marker")
        });
        let open = look();
        let mut child = k.take_child().unwrap();
        drop(k);
        let _ = child.wait();
        assert!(closed, "the keeper closed what it inherited: {open}");
        let _ = std::fs::remove_dir_all(&home);
    }
}
