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
//!   about 90 MB. That much stays in memory from the end of the download until Restart or the quit.
//! - **Later** (`update_at_quit`): the update is installed on the person's next quit, at the very end of the one
//!   exit path (`RunEvent::Exit` in lib.rs), after every pty and the bridge have been stopped. On macOS and Linux the
//!   bundled `omher_bridge.py` lives inside the app that the install replaces, so installing any earlier would swap
//!   the bridge under a running app, and a bridge restart (rule 7) would then start the new bridge against the old
//!   shell. On Windows the installer is told not to start omher again, since the person quit.
//!
//! Cancel aborts the download task; nothing was written anywhere, so a cancelled or failed download leaves nothing
//! behind. The bytes live only as long as this process: after a crash the next launch downloads again (and says so).
//! Only this module calls the updater's download and install (`tests/test_omher_boundary.py`).

use std::sync::Mutex;

use serde::Serialize;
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

/// The shell's held update and the download that runs, if any.
#[derive(Default)]
pub struct Updates {
    stash: Stash<Held>,
    task: Mutex<Option<AbortHandle>>,
}

impl Updates {
    /// Called last in `RunEvent::Exit`, after every pty and the bridge were stopped: the update the person chose
    /// Later for. On Windows the installer starts without starting omher again and the process ends here.
    pub fn install_at_quit(&self) {
        if let Some(h) = self.stash.take_for_quit() {
            if let Err(e) = h.update.restart_after_install(false).install(&h.bytes) {
                eprintln!("omher: the update did not install at quit: {e}");
            }
        }
    }
}

/// Download the update the page's check found (`rid`, the plugin's own resource for it) and hold it, verified.
/// Resolves when it is held; a cancel ends it with "cancelled".
#[tauri::command]
pub async fn update_download(webview: Webview, updates: State<'_, Updates>, rid: tauri::ResourceId, on_event: Channel<Progress>) -> Result<(), String> {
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
    updates.stash.later()
}

/// The version of the update the shell holds downloaded and verified, if any (the page reloaded since).
#[tauri::command]
pub fn update_held(updates: State<'_, Updates>) -> Option<String> {
    updates.stash.held(|h| h.update.version.clone())
}

/// Restart to update: install the held update now. The page has saved what is open before it calls this. On
/// Windows the shell first does what a quit does, because the install ends the process inside the call; on macOS
/// and Linux it returns and the page relaunches. A failed install keeps the bytes for Retry.
#[tauri::command]
pub async fn update_install(app: AppHandle, updates: State<'_, Updates>) -> Result<(), String> {
    let held = updates.stash.take().ok_or("no downloaded update")?;
    #[cfg(windows)]
    {
        crate::window_state::flush(&app);
        crate::quit_cleanup(&app);
    }
    let back = tauri::async_runtime::spawn_blocking(move || match held.update.install(&held.bytes) {
        Ok(()) => Ok(()),
        Err(e) => Err((held, e.to_string())),
    })
    .await
    .map_err(|e| e.to_string())?;
    match back {
        Ok(()) => Ok(()),
        Err((held, e)) => {
            app.state::<Updates>().stash.put_back(held);
            Err(e)
        }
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
