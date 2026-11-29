//! A downloaded update the shell holds until the person takes it (BOUNDARY rule 20). The page still asks Tauri's
//! updater for the update (`check`, the plugin's own command, against the one fixed `latest.json`); the shell then
//! downloads that same update through the plugin's `Update::download`, which verifies the signature against the
//! pinned key before it hands the bytes back, and keeps the verified bytes in memory, never on disk. Nothing is
//! installed until the person asks:
//!
//! - **Restart to update** (`update_install`): on macOS and Linux the plugin installs and the page relaunches. On
//!   Windows the plugin's install starts the installer and ends the process inside the same call
//!   (`std::process::exit(0)`, after its own `on_before_exit` hook, which only clears Tauri's resource tables), so
//!   nothing after it runs: the shell first does what a quit does (the window's frame, then `crate::quit_cleanup`:
//!   every pty, the chats, the peers and the bridge) and the page saved what is open before it asked.
//! - Payloads (1.2.4): the macOS `.app.tar.gz` about 10 MB, the Windows NSIS setup about 8 MB, the Linux AppImage
//!   about 90 MB. That much stays in memory from the end of the download until Restart or the quit, which may be
//!   days. It is kept on purpose: Later installs at quit only from bytes held here, dropping them would take that
//!   away, and writing them to disk is what rule 20 rules out; pages nobody touches are the first the system pages
//!   out under memory pressure.
//! - **Later** (`update_at_quit`): the update is installed on the person's next quit, at the very end of the one
//!   exit path (`RunEvent::Exit` in lib.rs), after every pty and the bridge have been stopped. On macOS and Linux the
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
//! only on Restart, while omher runs and the prompt can be answered, never at quit; and one the updater cannot
//! replace (a `.deb` or `.rpm` install, which is updated by installing the next package by hand, or an unknown
//! layout such as a development build) is told about the new version and pointed at its release page, with no
//! download. So the quit never reaches a password prompt (the plugin's `.deb` route runs `pkexec`, which waits).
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
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Os {
    Mac,
    Windows,
    Linux,
}

/// The decision: the system, the bundle the binary was built into (Tauri patches it in at bundle time), whether the
/// thing the updater replaces was found (the `.app` around the binary, the AppImage file) and whether this user can
/// write it and its folder.
pub fn mode(os: Os, bundle: Option<BundleType>, located: bool, writable: bool) -> Mode {
    match (os, bundle) {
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
    mode(os, tauri::utils::platform::bundle_type(), target.is_some(), writable)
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

/// The first line of `text`, the home folder written `~`, control characters dropped, at most `MESSAGE_MAX` long.
pub fn mask(text: &str, home: Option<&Path>) -> String {
    let mut line = text.lines().next().unwrap_or("").to_string();
    if let Some(h) = home.map(|h| h.to_string_lossy().trim_end_matches(['/', '\\']).to_string()).filter(|h| h.len() > 1) {
        line = line.replace(&h, "~");
    }
    let line: String = line.chars().filter(|c| !c.is_control()).collect();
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
    Failed { v: 1, version: version.chars().take(64).collect(), code: code_of(e).into(), message: mask(&e.to_string(), home) }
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

/// Read the record once and remove it. A symlink, a file over 4096 bytes or anything not exactly a record reads as
/// none (and is removed too).
pub fn take_failed(home: &Path) -> Option<Failed> {
    let path = failed_path(home);
    let meta = std::fs::symlink_metadata(&path).ok()?;
    let text = (meta.is_file() && meta.len() <= 4096).then(|| std::fs::read_to_string(&path).ok()).flatten();
    let _ = std::fs::remove_file(&path);
    serde_json::from_str::<Failed>(&text?).ok().filter(valid)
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
    /// Later for (only ever in `Mode::Full`, so nothing here asks for a password). On Windows the installer starts
    /// without starting omher again and the process ends here. A failure leaves the record the next launch reads.
    pub fn install_at_quit(&self) {
        if let Some(h) = self.stash.take_for_quit() {
            if let Err(e) = h.update.clone().restart_after_install(false).install(&h.bytes) {
                eprintln!("omher: the update did not install at quit: {e}");
                if let Ok(home) = crate::user_home() {
                    let _ = write_failed(&home, &failed_record(&h.update.version, &e, Some(&home)));
                }
            }
        }
    }
}

/// What this copy does with an update: `full`, `restart` or `manual`.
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
    if updates.mode == Mode::Manual {
        return Err("this copy of omher is updated by hand".into());
    }
    let update = (*webview.resources_table().get::<Update>(rid).map_err(|e| e.to_string())?).clone();
    let n = updates.stash.begin();
    let task = tauri::async_runtime::spawn(async move {
        let mut done = 0u64;
        let mut sent = 0u64;
        let got = update
            .download(
                |chunk, total| {
                    done += chunk as u64;
                    if done - sent >= PROGRESS_STEP || total == Some(done) || sent == 0 {
                        sent = done;
                        let _ = on_event.send(Progress { done, total });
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
    if let Some(old) = updates.task.lock().unwrap_or_else(|e| e.into_inner()).replace(task.inner().abort_handle()) {
        old.abort();
    }
    match task.await {
        Ok(Ok(held)) => {
            if updates.stash.finish(n, held) {
                Ok(())
            } else {
                Err("cancelled".into())
            }
        }
        Ok(Err(e)) => {
            updates.stash.failed(n);
            Err(e)
        }
        // the task was aborted (Cancel, or a newer download)
        Err(_) => Err("cancelled".into()),
    }
}

/// Stop the running download; it holds nothing afterwards.
#[tauri::command]
pub fn update_cancel(updates: State<'_, Updates>) {
    updates.stash.cancel();
    if let Some(task) = updates.task.lock().unwrap_or_else(|e| e.into_inner()).take() {
        task.abort();
    }
}

/// Later: install the held update when the person quits omher. False when nothing is held.
#[tauri::command]
pub fn update_at_quit(updates: State<'_, Updates>) -> bool {
    updates.mode == Mode::Full && updates.stash.later()
}

/// The version of the update the shell holds downloaded and verified, if any (the page reloaded since).
#[tauri::command]
pub fn update_held(updates: State<'_, Updates>) -> Option<String> {
    updates.stash.held(|h| h.update.version.clone())
}

/// Restart to update: install the held update now. The page has saved what is open before it calls this. On
/// Windows the shell first does what a quit does, because the install ends the process inside the call; on macOS
/// and Linux it returns and the page relaunches. A failed install on macOS and Linux keeps the bytes for Retry and
/// says why; on Windows every pty and the bridge are already stopped by then, so the shell leaves the failure record
/// and starts omher again on the version it has (`after_failed_install`).
#[tauri::command]
pub async fn update_install(app: AppHandle, updates: State<'_, Updates>) -> Result<(), String> {
    let held = updates.stash.take().ok_or("no downloaded update")?;
    let stopped = cfg!(windows);
    if stopped {
        crate::window_state::flush(&app);
        crate::quit_cleanup(&app);
    }
    let back = tauri::async_runtime::spawn_blocking(move || match held.update.install(&held.bytes) {
        Ok(()) => Ok(()),
        Err(e) => Err((held, e)),
    })
    .await
    .map_err(|e| e.to_string())?;
    match back {
        Ok(()) => Ok(()),
        Err((held, e)) => match after_failed_install(stopped) {
            AfterFail::Retry => {
                app.state::<Updates>().stash.put_back(held);
                Err(e.to_string())
            }
            AfterFail::Relaunch => {
                if let Ok(home) = crate::user_home() {
                    let _ = write_failed(&home, &failed_record(&held.update.version, &e, Some(&home)));
                }
                app.restart()
            }
        },
    }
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
        assert_eq!(mode(Os::Mac, Some(B::App), true, true), Mode::Full);
        assert_eq!(mode(Os::Windows, Some(B::Nsis), true, true), Mode::Full);
        assert_eq!(mode(Os::Linux, Some(B::AppImage), true, true), Mode::Full);
        // these may ask for an administrator's password: only on Restart, while omher runs
        assert_eq!(mode(Os::Mac, Some(B::App), true, false), Mode::Restart);
        assert_eq!(mode(Os::Windows, Some(B::Msi), true, true), Mode::Restart);
        // these the updater cannot replace (a package manager's install, a read-only AppImage, an unknown layout)
        assert_eq!(mode(Os::Linux, Some(B::Deb), false, false), Mode::Manual);
        assert_eq!(mode(Os::Linux, Some(B::Rpm), false, true), Mode::Manual);
        assert_eq!(mode(Os::Linux, Some(B::AppImage), true, false), Mode::Manual);
        assert_eq!(mode(Os::Linux, Some(B::AppImage), false, true), Mode::Manual, "built as an AppImage, not run as one");
        assert_eq!(mode(Os::Linux, None, false, false), Mode::Manual);
        assert_eq!(mode(Os::Windows, None, true, true), Mode::Manual);
        assert_eq!(mode(Os::Mac, Some(B::App), false, true), Mode::Manual, "a binary outside any .app (cargo run)");
        // a .deb never reaches the plugin's pkexec route: no download, so nothing is held for the quit
        let u = Updates::new(Mode::Manual);
        assert!(u.stash.take_for_quit().is_none());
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
        assert_eq!(take_failed(&home), Some(f));
        assert_eq!(take_failed(&home), None, "read once");
        // anything else reads as none, and is removed
        std::fs::write(failed_path(&home), r#"{"v":1,"version":"1.2.5","code":"rm -rf","message":""}"#).unwrap();
        assert_eq!(take_failed(&home), None);
        assert!(!failed_path(&home).exists());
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
        let install = exit.find(".install_at_quit()").expect("the exit path installs a Later update");
        assert!(cleanup < install, "the update installs only after every pty and the bridge stopped");
        let me = include_str!("updates.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        assert_eq!(me.matches(".install(&").count(), 2, "Restart to update and the quit");
        assert_eq!(me.matches(".download(").count(), 1);
    }
}
