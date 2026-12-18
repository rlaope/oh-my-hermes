//! A downloaded update the shell holds until the person takes it (BOUNDARY rule 20). The page still asks Tauri's
//! updater for the update (`check`, the plugin's own command, against the one fixed `latest.json`; the page's
//! capability allows that command only, so page script can neither download nor install through the plugin); the
//! shell then downloads that same update through the plugin's `Update::download`, which verifies the signature
//! against the pinned key before it hands the bytes back, and keeps the verified bytes in memory, never on disk. The
//! install takes no handle from the page: it installs only the bytes the shell holds. Nothing is installed until the
//! person asks:
//!
//! - **Restart to update** (`update_install`): first what the tray's Quit does, on every system
//!   (`session_end::quit_and_save`: nothing new starts, the page is told and saves the resume snapshot and the
//!   terminal history once, at most 3 s). Then on macOS and Linux the plugin installs and the page relaunches. On
//!   Windows the plugin's install starts the installer and ends the process inside the same call
//!   (`std::process::exit(0)`, after its own `on_before_exit` hook, which only clears Tauri's resource tables), so
//!   nothing after it runs: the shell first does what a quit does (the window's frame, then `crate::quit_cleanup`:
//!   every pty, the chats, the peers and the bridge).
//! - Payloads (1.2.4): the macOS `.app.tar.gz` about 10 MB, the Windows NSIS setup about 8 MB, the Linux AppImage
//!   about 90 MB. That much stays in memory from the end of the download until Restart or the quit, which may be
//!   days. It is kept on purpose: Later installs at quit only from bytes held here, dropping them would take that
//!   away, and writing them to disk is what rule 20 rules out; pages nobody touches are the first the system pages
//!   out under memory pressure.
//! - **Later** (`update_at_quit`): the update is installed on the person's next quit, at the very end of the one
//!   exit path (`RunEvent::Exit` in lib.rs), after every pty and the bridge have been stopped. Not when the
//!   operating system ends omher (a logoff, restart or shutdown, an installer closing omher:
//!   `session_end::ended_by_os`): the installer would start as the session goes away, be killed halfway or run
//!   beside another one. The next launch then finds the page's pending marker and downloads the update again. On macOS and Linux the
//!   bundled `omher_bridge.py` lives inside the app that the install replaces, so installing any earlier would swap
//!   the bridge under a running app, and a bridge restart (rule 7) would then start the new bridge against the old
//!   shell. On Windows the installer is told not to start omher again, since the person quit.
//!
//! Cancel aborts the download task; nothing was written anywhere, so a cancelled or failed download leaves nothing
//! behind. The bytes live only as long as this process: after a crash the next launch downloads again (and says so).
//! Only this module calls the updater's download and install (`tests/test_omher_boundary.py`).
//!
//! What this copy can do is decided once at start (`mode`): an install the updater replaces without asking anyone
//! (a macOS app the user can write, an NSIS install, an AppImage in a folder the user can write) offers everything;
//! one that may ask for an administrator's password (a macOS app the user cannot write, an MSI install) installs
//! only on Restart, while omher runs and the prompt can be answered, never at quit; a macOS copy run from its disk
//! image or moved aside by App Translocation (a read-only volume, which no password makes writable) downloads
//! nothing and is told to move omher to Applications first; and one the updater cannot replace (a `.deb` or `.rpm`
//! install, which is updated by installing the next package by hand, or an unknown layout such as a development
//! build) is told about the new version and pointed at its release page, with no download. So the quit never reaches
//! a password prompt (the plugin's `.deb` route runs `pkexec`, which waits).
//!
//! A failed install that the person cannot see happen (at quit, or on Windows after the shell stopped everything
//! for the installer) leaves `~/.omher/update-failed.json` (owner-only, written through a new temporary file): the
//! version, a reason code and the first line of the error with the home folder masked, nothing else. The next
//! launch reads it once, removes it, and says that the update could not be installed and why. On Windows the
//! Restart path then starts omher again on the version it has, into what the page saved before the install; that
//! start installs nothing, so it cannot loop.

use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::utils::config::BundleType;
use tokio::task::AbortHandle;
use tauri::ipc::Channel;
use tauri::{AppHandle, Manager, State, Webview};
use tauri_plugin_updater::Update;

/// Bytes between two progress messages to the page (and the last one always goes).
const PROGRESS_STEP: u64 = 256 * 1024;

/// What the page shows while a download runs: bytes so far and the size when the server sent one.
#[derive(Clone, Serialize, Debug, PartialEq)]
pub struct Progress {
    pub done: u64,
    pub total: Option<u64>,
}

/// One download at a time, then one held update. Generic so the order rules are tested without a real update.
enum Slot<T> {
    Empty,
    /// Download number `n` runs; a cancel or a newer download makes its result count for nothing.
    Fetching(u64),
    Ready { item: T, at_quit: bool },
}

pub struct Stash<T> {
    slot: Mutex<Slot<T>>,
    next: Mutex<u64>,
}

impl<T> Default for Stash<T> {
    fn default() -> Self {
        Stash { slot: Mutex::new(Slot::Empty), next: Mutex::new(0) }
    }
}

impl<T> Stash<T> {
    fn slot(&self) -> std::sync::MutexGuard<'_, Slot<T>> {
        self.slot.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// A new download starts: whatever was held or running before is dropped. Returns its number.
    pub fn begin(&self) -> u64 {
        let mut next = self.next.lock().unwrap_or_else(|e| e.into_inner());
        *next += 1;
        *self.slot() = Slot::Fetching(*next);
        *next
    }

    /// Download `n` finished with verified bytes: held, unless it was cancelled or replaced meanwhile.
    pub fn finish(&self, n: u64, item: T) -> bool {
        let mut slot = self.slot();
        if !matches!(*slot, Slot::Fetching(m) if m == n) {
            return false;
        }
        *slot = Slot::Ready { item, at_quit: false };
        true
    }

    /// Download `n` failed: nothing is held.
    pub fn failed(&self, n: u64) {
        let mut slot = self.slot();
        if matches!(*slot, Slot::Fetching(m) if m == n) {
            *slot = Slot::Empty;
        }
    }

    /// Cancel: a running download counts for nothing. A held update stays held.
    pub fn cancel(&self) {
        let mut slot = self.slot();
        if matches!(*slot, Slot::Fetching(_)) {
            *slot = Slot::Empty;
        }
    }

    /// Later: install the held update when omher quits. False when nothing is held.
    pub fn later(&self) -> bool {
        match &mut *self.slot() {
            Slot::Ready { at_quit, .. } => {
                *at_quit = true;
                true
            }
            _ => false,
        }
    }

    /// The held update, taken out to install it now (Restart to update).
    pub fn take(&self) -> Option<T> {
        let mut slot = self.slot();
        match std::mem::replace(&mut *slot, Slot::Empty) {
            Slot::Ready { item, .. } => Some(item),
            other => {
                *slot = other;
                None
            }
        }
    }

    /// An install that failed gives the bytes back, so Retry installs again without downloading again.
    pub fn put_back(&self, item: T) {
        let mut slot = self.slot();
        if matches!(*slot, Slot::Empty) {
            *slot = Slot::Ready { item, at_quit: false };
        }
    }

    /// At quit: the held update only when the person chose Later.
    pub fn take_for_quit(&self) -> Option<T> {
        let mut slot = self.slot();
        if matches!(*slot, Slot::Ready { at_quit: true, .. }) {
            if let Slot::Ready { item, .. } = std::mem::replace(&mut *slot, Slot::Empty) {
                return Some(item);
            }
        }
        None
    }

    /// Whether an update is held, and its name (`held` is given the item to name it).
    pub fn held<R>(&self, name: impl Fn(&T) -> R) -> Option<R> {
        match &*self.slot() {
            Slot::Ready { item, .. } => Some(name(item)),
            _ => None,
        }
    }
}

/// The verified update and its bytes.
pub struct Held {
    update: Update,
    bytes: Vec<u8>,
}

/// What this copy of omher does with an update it found.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    /// Download, Restart to update, and Later (install at quit).
    Full,
    /// Download and Restart to update only: the install may ask for a password, which only a running omher can show.
    Restart,
    /// No download: the new version is named with a link to its release page.
    Manual,
    /// No download: a macOS copy running from a read-only place (its disk image, App Translocation), which the swap
    /// can never replace; the person is told to move omher to Applications.
    Move,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Os {
    Mac,
    Windows,
    Linux,
}

/// The decision: the system, the bundle the binary was built into (Tauri patches it in at bundle time), whether the
/// thing the updater replaces was found (the `.app` around the binary, the AppImage file), whether this user can
/// write it and its folder, and whether it lies where nothing can write it (`read_only`: a read-only volume or an
/// App Translocation path).
pub fn mode(os: Os, bundle: Option<BundleType>, located: bool, writable: bool, read_only: bool) -> Mode {
    match (os, bundle) {
        (Os::Mac, Some(BundleType::App | BundleType::Dmg)) if located && read_only => Mode::Move,
        (Os::Mac, Some(BundleType::App | BundleType::Dmg)) if located => {
            if writable {
                Mode::Full
            } else {
                Mode::Restart
            }
        }
        (Os::Windows, Some(BundleType::Nsis)) => Mode::Full,
        (Os::Windows, Some(BundleType::Msi)) => Mode::Restart,
        (Os::Linux, Some(BundleType::AppImage)) if located && writable => Mode::Full,
        _ => Mode::Manual,
    }
}

/// This copy's mode, read once at start.
pub fn this_mode() -> Mode {
    let os = if cfg!(target_os = "macos") {
        Os::Mac
    } else if cfg!(windows) {
        Os::Windows
    } else {
        Os::Linux
    };
    let target = match os {
        Os::Mac => std::env::current_exe()
            .ok()
            .and_then(|exe| exe.ancestors().find(|p| p.extension().is_some_and(|e| e == "app")).map(Path::to_path_buf)),
        // the plugin installs over the file `APPIMAGE` names (its lib.rs), and only inside a running AppImage
        Os::Linux => crate::appimage::in_appimage().then(|| std::env::var_os("APPIMAGE").map(PathBuf::from)).flatten(),
        Os::Windows => std::env::current_exe().ok(),
    };
    let writable = target.as_deref().is_some_and(writable_here);
    let read_only = os == Os::Mac && target.as_deref().is_some_and(|p| translocated(p) || read_only_volume(p));
    mode(os, tauri::utils::platform::bundle_type(), target.is_some(), writable, read_only)
}

/// Whether `app` is a copy macOS runs from a randomised read-only mount (App Translocation, for an app opened from
/// where it was downloaded without being moved): `/private/var/folders/…/AppTranslocation/<id>/d/omher.app`.
pub fn translocated(app: &Path) -> bool {
    app.components().any(|c| c.as_os_str() == "AppTranslocation")
}

/// Whether the volume `p` lies on is mounted read-only (a disk image, the translocation mount).
fn read_only_volume(p: &Path) -> bool {
    #[cfg(target_os = "macos")]
    {
        use std::os::unix::ffi::OsStrExt;
        let Ok(c) = std::ffi::CString::new(p.as_os_str().as_bytes()) else { return false };
        // SAFETY: statfs fills the struct it is given; `c` is a NUL-terminated path that outlives the call
        let mut st: libc::statfs = unsafe { std::mem::zeroed() };
        unsafe { libc::statfs(c.as_ptr(), &mut st) == 0 && st.f_flags & libc::MNT_RDONLY as u32 != 0 }
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = p;
        false
    }
}

/// Whether this user can write `p` and the folder it is in (the install renames one into the other).
fn writable_here(p: &Path) -> bool {
    #[cfg(unix)]
    {
        use std::os::unix::ffi::OsStrExt;
        let ok = |p: &Path| std::ffi::CString::new(p.as_os_str().as_bytes()).is_ok_and(|c| unsafe { libc::access(c.as_ptr(), libc::W_OK) } == 0);
        ok(p) && p.parent().is_some_and(ok)
    }
    #[cfg(not(unix))]
    {
        let _ = p;
        true
    }
}

/// A failed install the person did not see: what the next launch says.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Failed {
    pub v: u8,
    pub version: String,
    /// `permission`, `space`, `signature`, `restore` or `other`.
    pub code: String,
    pub message: String,
}

const CODES: [&str; 5] = ["permission", "space", "signature", "restore", "other"];
/// The longest message kept, in characters.
const MESSAGE_MAX: usize = 160;

pub fn failed_path(home: &Path) -> PathBuf {
    home.join(".omher").join("update-failed.json")
}

/// Characters that reorder the text around them (the bidirectional marks, embeddings, overrides and isolates): an
/// error message shown in the app keeps none, so a path cannot read backwards.
fn bidi(c: char) -> bool {
    matches!(c, '\u{061C}' | '\u{200E}' | '\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
}

/// `text` without control or bidirectional characters.
fn plain(text: &str) -> String {
    text.chars().filter(|c| !c.is_control() && !bidi(*c)).collect()
}

/// The first line of `text`, the home folder written `~`, control and bidirectional characters dropped, at most
/// `MESSAGE_MAX` long.
pub fn mask(text: &str, home: Option<&Path>) -> String {
    let mut line = text.lines().next().unwrap_or("").to_string();
    if let Some(h) = home.map(|h| h.to_string_lossy().trim_end_matches(['/', '\\']).to_string()).filter(|h| h.len() > 1) {
        line = line.replace(&h, "~");
    }
    let line = plain(&line);
    let line = line.trim();
    if line.chars().count() > MESSAGE_MAX {
        let cut: String = line.chars().take(MESSAGE_MAX - 1).collect();
        format!("{cut}…")
    } else {
        line.to_string()
    }
}

/// The reason code of an install error.
pub fn code_of(e: &tauri_plugin_updater::Error) -> &'static str {
    use tauri_plugin_updater::Error as E;
    match e {
        E::Io(io) if io.kind() == std::io::ErrorKind::PermissionDenied => "permission",
        E::Io(io) if io.kind() == std::io::ErrorKind::StorageFull => "space",
        E::Minisign(_) => "signature",
        E::PreviousAppNotRestored(_) => "restore",
        _ => "other",
    }
}

pub fn failed_record(version: &str, e: &tauri_plugin_updater::Error, home: Option<&Path>) -> Failed {
    failed_with(version, code_of(e), &e.to_string(), home)
}

/// The record from its parts (an install whose task itself failed has no updater error to read a code from).
pub fn failed_with(version: &str, code: &str, message: &str, home: Option<&Path>) -> Failed {
    Failed { v: 1, version: version.chars().take(64).collect(), code: code.into(), message: mask(message, home) }
}

fn valid(f: &Failed) -> bool {
    f.v == 1
        && !f.version.is_empty()
        && f.version.len() <= 64
        && f.version.chars().all(|c| c.is_ascii_alphanumeric() || ".+-".contains(c))
        && CODES.contains(&f.code.as_str())
        && f.message.chars().count() <= MESSAGE_MAX
}

/// Write the record through a new temporary file in the same folder, owner-only on Unix.
pub fn write_failed(home: &Path, f: &Failed) -> Result<(), String> {
    use std::io::Write;
    let path = failed_path(home);
    let dir = path.parent().ok_or("no folder")?;
    std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    let body = serde_json::to_string(f).map_err(|e| e.to_string())? + "\n";
    let tmp = dir.join("update-failed.json.tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut open = std::fs::OpenOptions::new();
    // create_new: never writes through a symlink someone left at the temp name
    open.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600);
    }
    let written = open.open(&tmp).and_then(|mut w| w.write_all(body.as_bytes()).and_then(|_| w.sync_all()));
    if let Err(e) = written {
        let _ = std::fs::remove_file(&tmp);
        return Err(e.to_string());
    }
    std::fs::rename(&tmp, &path).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        e.to_string()
    })
}

/// The longest record read.
const FAILED_MAX: u64 = 4096;

/// Read the record once and remove it. A symlink, a file over 4096 bytes or anything not exactly a record reads as
/// none (and is removed too). The file is opened once, without following a link (`O_NOFOLLOW`; on Windows the
/// reparse point itself is opened), and the open handle is what is checked and read, at most the bound plus one
/// byte, so a link or a large file put there between a check and the read is never followed or read whole. The
/// message comes back without control or bidirectional characters, whoever wrote the file.
pub fn take_failed(home: &Path) -> Option<Failed> {
    use std::io::Read;
    let path = failed_path(home);
    let mut open = std::fs::OpenOptions::new();
    open.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_FLAG_OPEN_REPARSE_POINT: u32 = 0x0020_0000;
        open.custom_flags(FILE_FLAG_OPEN_REPARSE_POINT);
    }
    let text = open.open(&path).ok().and_then(|f| {
        if !f.metadata().ok()?.is_file() {
            return None;
        }
        let mut text = String::new();
        f.take(FAILED_MAX + 1).read_to_string(&mut text).ok()?;
        (text.len() as u64 <= FAILED_MAX).then_some(text)
    });
    let _ = std::fs::remove_file(&path);
    let mut f = serde_json::from_str::<Failed>(&text?).ok().filter(valid)?;
    f.message = plain(&f.message);
    Some(f)
}

/// The shell's held update, the download that runs, if any, and this copy's mode.
pub struct Updates {
    stash: Stash<Held>,
    task: Mutex<Option<AbortHandle>>,
    mode: Mode,
}

impl Updates {
    pub fn new(mode: Mode) -> Self {
        Updates { stash: Stash::default(), task: Mutex::new(None), mode }
    }

    /// Called last in `RunEvent::Exit`, after every pty and the bridge were stopped: the update the person chose
    /// Later for (only ever in `Mode::Full`, so nothing here asks for a password), at the person's own quit only. When
    /// the operating system ends omher (`by_os`: a logoff, restart or shutdown, an installer closing omher) nothing
    /// installs; the bytes go with the process and the next launch downloads them again. On Windows the installer
    /// starts without starting omher again and the process ends here. A failure leaves the record the next launch
    /// reads.
    pub fn install_at_quit(&self, by_os: bool) {
        self.quit_with(by_os, crate::user_home().ok().as_deref(), |h| h.update.clone().restart_after_install(false).install(&h.bytes));
    }

    /// The quit's install, with the step that runs the platform's installer given (`install_at_quit` passes the
    /// updater's own; the test rig, `updates_rig.rs`, records the call instead) and the home folder the failure record
    /// goes to.
    fn quit_with(&self, by_os: bool, home: Option<&Path>, install: impl FnOnce(&Held) -> Result<(), tauri_plugin_updater::Error>) {
        if let Some(h) = quit_install(&self.stash, by_os) {
            if let Err(e) = install(&h) {
                eprintln!("omher: the update did not install at quit: {e}");
                if let Some(home) = home {
                    let _ = write_failed(home, &failed_record(&h.update.version, &e, Some(home)));
                }
            }
        }
    }

    /// Later: install the held update when the person quits omher, only in `Mode::Full` (an install that may ask for a
    /// password never runs at quit). False when nothing is held or this copy installs only on Restart.
    fn later(&self) -> bool {
        self.mode == Mode::Full && self.stash.later()
    }

    /// A spawned download can report progress before its abort handle reaches us. If Cancel or a newer download
    /// won that race, abort this task without replacing the newer handle. Both paths lock task before stash.
    fn register_download(&self, n: u64, task: AbortHandle) {
        let mut running = self.task.lock().unwrap_or_else(|e| e.into_inner());
        if !matches!(*self.stash.slot(), Slot::Fetching(m) if m == n) {
            task.abort();
        } else if let Some(old) = running.replace(task) {
            old.abort();
        }
    }

    /// Cancel: the running download counts for nothing and is stopped; it holds nothing afterwards.
    fn cancel(&self) {
        let mut running = self.task.lock().unwrap_or_else(|e| e.into_inner());
        self.stash.cancel();
        if let Some(task) = running.take() {
            task.abort();
        }
    }

    /// Download `update` (the plugin verifies its signature against the pinned key before it hands the bytes back) and
    /// hold it, telling `progress` as it goes. Resolves when it is held; a cancel or a newer download ends it with
    /// "cancelled".
    async fn fetch(&self, update: Update, mut progress: impl FnMut(Progress) + Send + 'static) -> Result<(), String> {
        let n = self.stash.begin();
        let task = tauri::async_runtime::spawn(async move {
            let mut done = 0u64;
            let mut sent = 0u64;
            let got = update
                .download(
                    |chunk, total| {
                        done += chunk as u64;
                        if done - sent >= PROGRESS_STEP || total == Some(done) || sent == 0 {
                            sent = done;
                            progress(Progress { done, total });
                        }
                    },
                    || {},
                )
                .await;
            // the buffer grew by doubling: hold only what the payload needs until Restart or the quit
            got.map(|mut bytes| {
                bytes.shrink_to_fit();
                Held { update, bytes }
            })
            .map_err(|e| e.to_string())
        });
        self.register_download(n, task.inner().abort_handle());
        match task.await {
            Ok(Ok(held)) => {
                if self.stash.finish(n, held) {
                    Ok(())
                } else {
                    Err("cancelled".into())
                }
            }
            Ok(Err(e)) => {
                self.stash.failed(n);
                Err(e)
            }
            // the task was aborted (Cancel, or a newer download)
            Err(_) => Err("cancelled".into()),
        }
    }
}

/// What the exit installs: the Later update at the person's quit; nothing when the operating system ends omher (the
/// held update is dropped with the process, and the next launch downloads it again).
pub fn quit_install<T>(stash: &Stash<T>, by_os: bool) -> Option<T> {
    let held = stash.take_for_quit();
    if by_os && held.is_some() {
        eprintln!("omher: the computer is ending the session, so the update waits for the next launch");
        return None;
    }
    held
}

/// What this copy does with an update: `full`, `restart`, `move` or `manual`.
#[tauri::command]
pub fn update_mode(updates: State<'_, Updates>) -> Mode {
    updates.mode
}

/// The failed install the last run left (read once, then removed), if any.
#[tauri::command]
pub fn update_failed() -> Option<Failed> {
    take_failed(&crate::user_home().ok()?)
}

/// Download the update the page's check found (`rid`, the plugin's own resource for it) and hold it, verified.
/// Resolves when it is held; a cancel ends it with "cancelled".
#[tauri::command]
pub async fn update_download(webview: Webview, updates: State<'_, Updates>, rid: tauri::ResourceId, on_event: Channel<Progress>) -> Result<(), String> {
    if matches!(updates.mode, Mode::Manual | Mode::Move) {
        return Err("this copy of omher is updated by hand".into());
    }
    let update = (*webview.resources_table().get::<Update>(rid).map_err(|e| e.to_string())?).clone();
    // only an update the plugin's check found as the shell would have asked for it: no proxy, headers or other
    // platform's build that page script put into its check
    if !plain_check(update.proxy.is_some(), update.headers.len(), &update.target, std::env::consts::OS) {
        return Err("not an update check this omher made".into());
    }
    updates
        .fetch(update, move |p| {
            let _ = on_event.send(p);
        })
        .await
}

/// Stop the running download; it holds nothing afterwards.
#[tauri::command]
pub fn update_cancel(updates: State<'_, Updates>) {
    updates.cancel();
}

/// Later: install the held update when the person quits omher. False when nothing is held.
#[tauri::command]
pub fn update_at_quit(updates: State<'_, Updates>) -> bool {
    updates.later()
}

/// The version of the update the shell holds downloaded and verified, if any (the page reloaded since).
#[tauri::command]
pub fn update_held(updates: State<'_, Updates>) -> Option<String> {
    updates.stash.held(|h| h.update.version.clone())
}

/// Whether an update came from a check as the shell makes it: the plugin's own fixed endpoint with no proxy and no
/// extra headers, for this system's own target (the plugin's `{{target}}` is `darwin`, `windows` or `linux` unless a
/// caller names another).
pub fn plain_check(proxy: bool, headers: usize, target: &str, os: &str) -> bool {
    let own = match os {
        "macos" => "darwin",
        other => other,
    };
    !proxy && headers == 0 && target == own
}

/// Restart to update: install the held update now (never a handle from the page: the bytes the shell holds). First
/// what the tray's Quit does, on every system (`session_end::quit_and_save`): nothing new starts, the page is told,
/// and it saves the resume snapshot and the terminal history once while the terminals still run. On Windows the
/// shell then does what a quit does, because the install ends the process inside the call; on macOS and Linux it
/// returns and the page relaunches. A failed install on macOS and Linux calls the quit off, keeps the bytes for Retry
/// and says why; on Windows every pty and the bridge are already stopped by then, so the shell leaves the failure
/// record and starts omher again on the version it has (`after_failed_install`), also when the install's own task
/// failed.
///
/// `keep` (Settings › Terminal "Keep running across updates", rule 69): the TERMINALS rows whose programs
/// go on across the restart, each a session id and its row's link id. On macOS a keeper is started first, from this
/// app before the install swaps it, and those rows' output is held for it before the page saves (keep.rs); the exit
/// that relaunches omher hands them over. A failed install calls that off: their output goes back to the page and the
/// keeper exits holding nothing. Elsewhere, or with none named, nothing of this happens.
#[tauri::command]
pub async fn update_install(app: AppHandle, updates: State<'_, Updates>, keep: Option<Vec<(u32, String)>>) -> Result<(), String> {
    let held = updates.stash.take().ok_or("no downloaded update")?;
    let keeping = match keep.filter(|k| !k.is_empty() && crate::keep::supported()) {
        Some(rows) => {
            let app = app.clone();
            tauri::async_runtime::spawn_blocking(move || keep_prepare(&app, rows)).await.unwrap_or(None)
        }
        None => None,
    };
    let ask = app.clone();
    if !tauri::async_runtime::spawn_blocking(move || crate::session_end::quit_and_save(&ask)).await.unwrap_or(false) {
        eprintln!("omher: the page did not save within the wait before the update");
    }
    let stopped = cfg!(windows);
    if stopped {
        crate::window_state::flush(&app);
        crate::quit_cleanup(&app);
    }
    let version = held.update.version.clone();
    let joined = tauri::async_runtime::spawn_blocking(move || match held.update.install(&held.bytes) {
        Ok(()) => Ok(()),
        Err(e) => Err((held, e)),
    })
    .await;
    // what failed, and the bytes back when the install gave them back (a task that panicked lost them)
    let (back, code, message) = match joined {
        Ok(Ok(())) => {
            keep_arm(keeping);
            return Ok(());
        }
        Ok(Err((held, e))) => (Some(held), code_of(&e), e.to_string()),
        Err(e) => (None, "other", e.to_string()),
    };
    keep_call_off(&app, keeping);
    match after_failed_install(stopped) {
        AfterFail::Retry => {
            crate::session_end::quit_called_off(&app);
            if let Some(held) = back {
                app.state::<Updates>().stash.put_back(held);
            }
            Err(message)
        }
        AfterFail::Relaunch => {
            if let Ok(home) = crate::user_home() {
                let _ = write_failed(&home, &failed_with(&version, code, &message, Some(&home)));
            }
            app.restart()
        }
    }
}

/// A keeper started for this Restart to update and the rows held for it (rule 69).
#[cfg(target_os = "macos")]
type Keeping = (crate::keep::Keeper, Vec<(u32, String)>, Vec<u32>);
#[cfg(not(target_os = "macos"))]
type Keeping = ();

/// Start the keeper from this binary and hold the named rows' output for it (keep.rs). `None` when the rows are out
/// of shape, no keeper can start (another one holds terminals, the home folder is unknown) or no row could be held:
/// then the restart stops every terminal as before.
#[cfg(target_os = "macos")]
fn keep_prepare(app: &AppHandle, rows: Vec<(u32, String)>) -> Option<Keeping> {
    if rows.len() > crate::keep::ROWS_MAX || rows.iter().any(|(_, l)| !crate::term_link::is_link_id(l)) {
        return None;
    }
    let home = crate::user_home().ok()?;
    let exe = crate::keep::this_exe()?;
    let keeper = crate::keep::Keeper::start(&exe, &home).map_err(|e| eprintln!("omher: no keeper for the terminals: {e}")).ok()?;
    let sessions = app.try_state::<crate::Shell>()?.sessions.clone();
    let ids: Vec<u32> = rows.iter().map(|(id, _)| *id).collect();
    let held = sessions.hold(&ids, std::time::Duration::from_millis(500));
    if held.is_empty() {
        return None;
    }
    let rows = rows.into_iter().filter(|(id, _)| held.contains(id)).collect();
    Some((keeper, rows, held))
}

#[cfg(not(target_os = "macos"))]
fn keep_prepare(_app: &AppHandle, _rows: Vec<(u32, String)>) -> Option<Keeping> {
    None
}

/// The install went through: the relaunch's exit hands the held rows to the keeper.
fn keep_arm(keeping: Option<Keeping>) {
    #[cfg(target_os = "macos")]
    if let Some((keeper, rows, _)) = keeping {
        crate::keep::arm(keeper, rows);
    }
    #[cfg(not(target_os = "macos"))]
    let _ = keeping;
}

/// The install failed: the held rows go back to the page and the keeper exits holding nothing.
fn keep_call_off(app: &AppHandle, keeping: Option<Keeping>) {
    #[cfg(target_os = "macos")]
    if let Some((keeper, _, held)) = keeping {
        if let Some(shell) = app.try_state::<crate::Shell>() {
            shell.sessions.unhold(&held);
        }
        drop(keeper);
    }
    #[cfg(not(target_os = "macos"))]
    let _ = (app, keeping);
}

#[derive(Debug, PartialEq, Eq)]
pub enum AfterFail {
    /// omher still runs as before: say why on the page, Retry installs the same bytes.
    Retry,
    /// The terminals and the bridge were stopped for the installer: start omher again into what the page saved,
    /// with the failure record for the next launch to show. That launch downloads nothing by itself, so no loop.
    Relaunch,
}

pub fn after_failed_install(stopped: bool) -> AfterFail {
    if stopped {
        AfterFail::Relaunch
    } else {
        AfterFail::Retry
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_download_is_held_only_after_it_finishes_and_never_after_a_cancel() {
        let s: Stash<&str> = Stash::default();
        let n = s.begin();
        assert_eq!(s.held(|v| *v), None);
        s.cancel();
        assert!(!s.finish(n, "0.2.5"), "a cancelled download holds nothing");
        assert_eq!(s.held(|v| *v), None);
        let n = s.begin();
        assert!(s.finish(n, "0.2.5"));
        assert_eq!(s.held(|v| *v), Some("0.2.5"));
        // a cancel after it finished keeps it: nothing runs any more
        s.cancel();
        assert_eq!(s.held(|v| *v), Some("0.2.5"));
    }

    #[test]
    fn a_newer_download_wins_over_an_older_one_that_finishes_late() {
        let s: Stash<&str> = Stash::default();
        let old = s.begin();
        let new = s.begin();
        assert!(!s.finish(old, "old"));
        assert!(s.finish(new, "new"));
        assert_eq!(s.held(|v| *v), Some("new"));
        // a failure of the old one does not drop the new one
        s.failed(old);
        assert_eq!(s.held(|v| *v), Some("new"));
    }

    #[test]
    fn a_failed_download_holds_nothing() {
        let s: Stash<&str> = Stash::default();
        let n = s.begin();
        s.failed(n);
        assert_eq!(s.take(), None);
        assert!(!s.later());
    }

    #[test]
    fn quit_installs_only_after_later() {
        let s: Stash<&str> = Stash::default();
        assert_eq!(s.take_for_quit(), None);
        let n = s.begin();
        s.finish(n, "0.2.5");
        // downloaded but the person has not chosen Later: a quit installs nothing and keeps nothing for later
        assert_eq!(s.take_for_quit(), None);
        assert_eq!(s.held(|v| *v), Some("0.2.5"));
        assert!(s.later());
        assert_eq!(s.take_for_quit(), Some("0.2.5"));
        assert_eq!(s.take_for_quit(), None, "installed once");
    }

    #[test]
    fn restart_takes_it_and_a_failed_install_gives_it_back() {
        let s: Stash<&str> = Stash::default();
        let n = s.begin();
        s.finish(n, "0.2.5");
        s.later();
        let item = s.take().unwrap();
        assert_eq!(s.take_for_quit(), None, "taken for the restart: the quit has nothing to install");
        s.put_back(item);
        assert_eq!(s.held(|v| *v), Some("0.2.5"));
        // given back without the Later: a quit installs it only after Later again
        assert_eq!(s.take_for_quit(), None);
    }

    #[test]
    fn the_install_kind_decides_what_is_offered() {
        use BundleType as B;
        // the updater replaces these without asking anyone
        assert_eq!(mode(Os::Mac, Some(B::App), true, true, false), Mode::Full);
        assert_eq!(mode(Os::Windows, Some(B::Nsis), true, true, false), Mode::Full);
        assert_eq!(mode(Os::Linux, Some(B::AppImage), true, true, false), Mode::Full);
        // these may ask for an administrator's password: only on Restart, while omher runs
        assert_eq!(mode(Os::Mac, Some(B::App), true, false, false), Mode::Restart);
        assert_eq!(mode(Os::Windows, Some(B::Msi), true, true, false), Mode::Restart);
        // these the updater cannot replace (a package manager's install, a read-only AppImage, an unknown layout)
        assert_eq!(mode(Os::Linux, Some(B::Deb), false, false, false), Mode::Manual);
        assert_eq!(mode(Os::Linux, Some(B::Rpm), false, true, false), Mode::Manual);
        assert_eq!(mode(Os::Linux, Some(B::AppImage), true, false, false), Mode::Manual);
        assert_eq!(mode(Os::Linux, Some(B::AppImage), false, true, false), Mode::Manual, "built as an AppImage, not run as one");
        assert_eq!(mode(Os::Linux, None, false, false, false), Mode::Manual);
        assert_eq!(mode(Os::Windows, None, true, true, false), Mode::Manual);
        assert_eq!(mode(Os::Mac, Some(B::App), false, true, false), Mode::Manual, "a binary outside any .app (cargo run)");
        // a .deb never reaches the plugin's pkexec route: no download, so nothing is held for the quit
        let u = Updates::new(Mode::Manual);
        assert!(u.stash.take_for_quit().is_none());
    }

    #[test]
    fn a_macos_copy_on_a_read_only_volume_is_told_to_move_to_applications() {
        use BundleType as B;
        // run from its disk image or under App Translocation: no password makes it writable, so no Restart-only mode
        // whose swap would fail the same way every time
        assert_eq!(mode(Os::Mac, Some(B::App), true, false, true), Mode::Move);
        assert_eq!(mode(Os::Mac, Some(B::Dmg), true, true, true), Mode::Move);
        // a read-only flag means nothing off macOS or without the .app found
        assert_eq!(mode(Os::Mac, Some(B::App), false, false, true), Mode::Manual);
        assert_eq!(mode(Os::Windows, Some(B::Nsis), true, true, true), Mode::Full);
        assert!(translocated(Path::new("/private/var/folders/ab/xyz/T/AppTranslocation/1F2E-3D4C/d/omher.app")));
        assert!(!translocated(Path::new("/Applications/omher.app")));
        assert!(!translocated(Path::new("/Users/me/AppTranslocationNotes/omher.app")), "a whole path component only");
        assert_eq!(serde_json::to_value(Mode::Move).unwrap(), serde_json::json!("move"));
        // and the shell downloads nothing for it
        let me = include_str!("updates.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        assert!(me.contains("if matches!(updates.mode, Mode::Manual | Mode::Move) {"));
    }

    #[test]
    fn a_later_update_never_installs_as_the_operating_system_ends_the_session() {
        let held = || {
            let s: Stash<&str> = Stash::default();
            let n = s.begin();
            s.finish(n, "0.2.5");
            s.later();
            s
        };
        // the person's quit (tray Quit, ⌘Q, the last window): Later's update installs
        assert_eq!(quit_install(&held(), false), Some("0.2.5"));
        // a logoff, restart or shutdown, or an installer closing omher: nothing installs as the session goes away
        let s = held();
        assert_eq!(quit_install(&s, true), None);
        assert_eq!(s.held(|v| *v), None, "the bytes go with the process; the next launch downloads again");
        // without Later nothing installs either way
        let s: Stash<&str> = Stash::default();
        let n = s.begin();
        s.finish(n, "0.2.5");
        assert_eq!(quit_install(&s, false), None);
        // the exit path asks it with the session end's record
        let me = include_str!("updates.rs").replace("\r\n", "\n");
        assert!(me.contains("if let Some(h) = quit_install(&self.stash, by_os) {"));
    }

    #[test]
    fn only_a_check_as_the_shell_makes_it_is_downloaded() {
        assert!(plain_check(false, 0, "darwin", "macos"));
        assert!(plain_check(false, 0, "windows", "windows"));
        assert!(plain_check(false, 0, "linux", "linux"));
        // page script put a proxy, a header or another platform into its check
        assert!(!plain_check(true, 0, "darwin", "macos"));
        assert!(!plain_check(false, 1, "darwin", "macos"));
        assert!(!plain_check(false, 0, "windows", "macos"));
        assert!(!plain_check(false, 0, "darwin-aarch64-app", "macos"));
    }

    #[test]
    fn the_failure_record_is_masked_short_and_read_once() {
        let home = std::env::temp_dir().join(format!("omher-upd-failed-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let e = tauri_plugin_updater::Error::Io(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            format!("cannot rename {}/Applications/omher.app\nsecond line", home.display()),
        ));
        let f = failed_record("1.2.5", &e, Some(&home));
        assert_eq!(f.code, "permission");
        assert!(f.message.contains("~/Applications/omher.app"), "{}", f.message);
        assert!(!f.message.contains("second line") && !f.message.contains(home.to_str().unwrap()));
        assert_eq!(mask(&"x".repeat(500), None).chars().count(), MESSAGE_MAX);
        write_failed(&home, &f).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(failed_path(&home)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        assert_eq!(take_failed(&home), Some(f.clone()));
        assert_eq!(take_failed(&home), None, "read once");
        // anything else reads as none, and is removed
        std::fs::write(failed_path(&home), r#"{"v":1,"version":"1.2.5","code":"rm -rf","message":""}"#).unwrap();
        assert_eq!(take_failed(&home), None);
        assert!(!failed_path(&home).exists());
        // a file over the bound reads as none, even when its first 4096 bytes would parse
        let big = format!("{}{}", serde_json::to_string(&f).unwrap(), " ".repeat(5000));
        std::fs::write(failed_path(&home), big).unwrap();
        assert_eq!(take_failed(&home), None);
        // a message someone else wrote comes back without control or bidirectional characters
        let odd = Failed { message: "cannot write \u{202E}ppa.rehmo\u{202C} \u{1b}[31mnow".into(), ..f.clone() };
        std::fs::write(failed_path(&home), serde_json::to_string(&odd).unwrap()).unwrap();
        assert_eq!(take_failed(&home).unwrap().message, "cannot write ppa.rehmo [31mnow");
        assert_eq!(mask("a\u{2066}b\u{200F}c", None), "abc");
        #[cfg(unix)]
        {
            // a link to a valid record is not followed (and the link, not its target, is removed)
            let real = home.join("real.json");
            std::fs::write(&real, serde_json::to_string(&f).unwrap()).unwrap();
            std::os::unix::fs::symlink(&real, failed_path(&home)).unwrap();
            assert_eq!(take_failed(&home), None);
            assert!(real.exists() && std::fs::symlink_metadata(failed_path(&home)).is_err());
        }
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn a_failed_install_after_the_shell_stopped_everything_relaunches_once() {
        // Windows Restart to update: the terminals and the bridge are gone, so omher starts again into the saved
        // state (the record says why); elsewhere nothing was stopped and Retry installs the same bytes
        assert_eq!(after_failed_install(true), AfterFail::Relaunch);
        assert_eq!(after_failed_install(false), AfterFail::Retry);
        let me = include_str!("updates.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        assert!(me.contains("let stopped = cfg!(windows);"));
        // the relaunch writes the record before it restarts, and nothing in it downloads or installs
        let arm = &me[me.find("AfterFail::Relaunch => {").unwrap()..];
        let arm = &arm[..arm.find("app.restart()").unwrap()];
        assert!(arm.contains("write_failed(") && !arm.contains(".install(") && !arm.contains(".download("));
        // the install's task failing (a panic) is a failed install too: never a `?` that returns with omher stopped
        let install = &me[me.find("pub async fn update_install(").unwrap()..];
        let install = &install[..install.find("\n}\n").unwrap()];
        let task = &install[install.find("let joined = ").unwrap()..];
        assert!(!task[..task.find("match after_failed_install(stopped)").unwrap()].contains("?;"));
        assert!(install.contains("Err(e) => (None, \"other\", e.to_string()),"));
        // a failed install where omher still runs calls the quit off, so the gate and the autosaves come back
        let retry = &install[install.find("AfterFail::Retry => {").unwrap()..];
        assert!(retry[..retry.find("Err(message)").unwrap()].contains("session_end::quit_called_off(&app);"));
    }

    #[test]
    fn restart_to_update_starts_as_the_tray_quit_does_before_anything_is_stopped_or_installed() {
        let me = include_str!("updates.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        let install = &me[me.find("pub async fn update_install(").unwrap()..];
        let save = install.find("crate::session_end::quit_and_save(&ask)").expect("the page saves first, on every system");
        assert!(save < install.find("crate::quit_cleanup(&app);").unwrap());
        assert!(save < install.find(".install(&held.bytes)").unwrap());
        // the tray's Quit goes through the same function
        let end = include_str!("session_end.rs").replace("\r\n", "\n");
        let requested = &end[end.find("pub fn exit_requested<R: Runtime>").unwrap()..];
        assert!(requested[..requested.find("\n}\n").unwrap()].contains("quit_and_save(&app);"));
    }

    #[test]
    fn only_this_module_downloads_or_installs_through_the_updater() {
        // lib.rs registers the plugin and calls `install_at_quit` last in the exit path, after the cleanup
        let lib = include_str!("lib.rs").replace("\r\n", "\n");
        let lib = &lib[..lib.find("#[cfg(test)]").unwrap()];
        for call in [".download(", ".install(", "download_and_install", "UpdaterExt"] {
            assert!(!lib.contains(call), "lib.rs calls {call}");
        }
        let exit = &lib[lib.find("if let RunEvent::Exit = event {").unwrap()..];
        let cleanup = exit.find("quit_cleanup(handle);").expect("the exit path cleans up");
        let install = exit.find(".install_at_quit(session_end::ended_by_os());").expect("the exit path installs a Later update, at the person's quit only");
        assert!(cleanup < install, "the update installs only after every pty and the bridge stopped");
        let me = include_str!("updates.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        assert_eq!(me.matches(".install(&").count(), 2, "Restart to update and the quit");
        assert_eq!(me.matches(".download(").count(), 1);
    }
}

// The updater test rig: the real check, download, cancel, Later and quit paths against a feed made in the test (test
// builds only; nothing a production build reads can point the updater elsewhere).
#[cfg(all(test, not(windows)))]
#[path = "updates_rig.rs"]
mod rig;
