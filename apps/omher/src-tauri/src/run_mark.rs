//! Whether omher's last run ended cleanly (BOUNDARY rule 36). At start-up omher writes one small file,
//! `~/.omher/running.json`, that says it is running, and every orderly end removes it: the one exit path every quit
//! takes (`quit_cleanup` in lib.rs: the tray's Quit, ⌘Q, the window close that quits, Restart to update, a macOS
//! logout, Windows' confirmed session end) and, on Windows, the session end's question once the page has saved for it
//! (session_end.rs), since Windows may end the process before the exit path runs. A launch that finds the file was
//! preceded by an end that took none of those paths: a crash, a kill, a power loss (and, on Linux, a logout that ends
//! omher by `SIGTERM`, where omher saved nothing either). The page then asks which saved TERMINALS rows come back
//! instead of restoring them all (src/app/restoreAsk.ts).
//!
//! Only one omher owns the mark: the one holding an exclusive lock on `~/.omher/running.lock` for its whole life
//! ([`take_lock`]: `flock` on macOS and Linux, a file opened without sharing on Windows; the system lets go of either
//! when the process ends, however it ends). A second omher (macOS `open -n`; Windows and Linux exit a second launch
//! through the single-instance plugin first) cannot take it, reads a clean end and neither writes nor removes the
//! mark, so it never takes the first one's live mark for a crash or clears it at its own quit.
//!
//! The file holds only that fact: the version that wrote it, when that run started, and when the earlier runs that
//! also ended uncleanly within [`LOOP_WINDOW_MS`] started, for the crash-loop guard ([`verdict`]). It is written
//! owner-only through a new temporary file renamed into place. A missing, damaged or unreadable file, a symlink, a
//! file over [`MAX_FILE`] bytes, another version of it or a field out of shape reads as a clean end: a doubt never
//! puts up the question. The page learns the answer before its first script runs (`page_script`, the main window's
//! initialization script in window_state.rs), so the saved list is decided before the first render.
//!
//! Numbers: kasaterm (2rami/kasaterm, MIT) asks what to restore on every launch and keeps no crash count, so the
//! window and the count here are omher's own: two unclean ends whose runs started within ten minutes.
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

/// The file's largest size; anything bigger is not omher's mark.
pub const MAX_FILE: u64 = 1024;
/// Unclean ends whose runs started within this long of a launch count toward the crash-loop guard.
pub const LOOP_WINDOW_MS: u64 = 10 * 60 * 1000;
/// This many unclean ends within [`LOOP_WINDOW_MS`] are a crash loop: the next launch ticks nothing.
pub const LOOP_ENDS: usize = 2;
/// Earlier unclean ends kept in the file.
const KEEP_ENDS: usize = 4;
/// A version string's longest form.
const VERSION_MAX: usize = 32;

/// The file's one shape.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Mark {
    pub v: u8,
    /// The version of omher that wrote it.
    pub version: String,
    /// When that run started, ms since the epoch.
    pub started: u64,
    /// When the earlier runs that ended uncleanly started (within [`LOOP_WINDOW_MS`] of `started`), oldest first.
    pub unclean: Vec<u64>,
}

impl Mark {
    fn valid(&self) -> bool {
        self.v == 1 && is_version(&self.version) && self.unclean.len() <= KEEP_ENDS
    }
}

/// What the page is told about the end before this launch.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LastEnd {
    /// The run before this one did not end through an orderly path.
    pub unclean: bool,
    /// It was the second unclean end within [`LOOP_WINDOW_MS`] or more.
    #[serde(rename = "loop")]
    pub looped: bool,
    /// The version that run was, when it differs from this one (an update came in between).
    pub from: Option<String>,
    /// This run's start, ms since the epoch: the page asks once per run, not again on a reload.
    pub launch: u64,
}

/// A version as omher writes one: digits, letters, `.`, `+` and `-`, at most [`VERSION_MAX`] characters.
fn is_version(s: &str) -> bool {
    !s.is_empty() && s.len() <= VERSION_MAX && s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'+' | b'-'))
}

pub fn path(home: &Path) -> PathBuf {
    home.join(".omher").join("running.json")
}

/// The mark left by the last run, or `None` (a clean end) when there is none or it is not a mark omher wrote. It is
/// looked at by name, then opened without following a link and without waiting (macOS and Linux: `O_NOFOLLOW |
/// O_NONBLOCK`, so a link or a FIFO swapped in after the look is never followed or waited on), and read only when what
/// was opened is a regular file of at most [`MAX_FILE`] bytes.
pub fn read(home: &Path) -> Option<Mark> {
    let path = path(home);
    let meta = std::fs::symlink_metadata(&path).ok()?;
    if !meta.file_type().is_file() || meta.len() > MAX_FILE {
        return None;
    }
    let mut open = std::fs::OpenOptions::new();
    open.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);
    }
    let f = open.open(&path).ok()?;
    f.metadata().ok().filter(|m| m.is_file() && m.len() <= MAX_FILE)?;
    let mut text = String::new();
    f.take(MAX_FILE + 1).read_to_string(&mut text).ok()?;
    if text.len() as u64 > MAX_FILE {
        return None;
    }
    serde_json::from_str::<Mark>(&text).ok().filter(Mark::valid)
}

/// Write the mark through a new temporary file in the same folder, owner-only on macOS and Linux.
pub fn write(home: &Path, mark: &Mark) -> Result<(), String> {
    use std::io::Write;
    let path = path(home);
    let dir = path.parent().ok_or("no folder for running.json")?;
    std::fs::create_dir_all(dir).map_err(|e| format!("could not make {}: {e}", dir.display()))?;
    let body = serde_json::to_string(mark).map_err(|e| e.to_string())? + "\n";
    let tmp = dir.join("running.json.tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut open = std::fs::OpenOptions::new();
    // create_new: never writes through a symlink someone left at the temp name
    open.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600);
    }
    let written = open.open(&tmp).and_then(|mut f| f.write_all(body.as_bytes()).and_then(|_| f.sync_all()));
    if let Err(e) = written {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("could not write {}: {e}", tmp.display()));
    }
    std::fs::rename(&tmp, &path).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        format!("could not write {}: {e}", path.display())
    })?;
    // the rename itself reaches the disk with the folder (macOS and Linux), so a power loss right after keeps the mark
    #[cfg(unix)]
    if let Ok(d) = std::fs::File::open(dir) {
        let _ = d.sync_all();
    }
    Ok(())
}

pub fn lock_path(home: &Path) -> PathBuf {
    home.join(".omher").join("running.lock")
}

/// Take the lock that makes this process the mark's owner; the open file holds it until the process ends. `None` when
/// another process holds it (or it cannot be made): then the mark is neither read nor written by this one.
pub fn take_lock(home: &Path) -> Option<std::fs::File> {
    let path = lock_path(home);
    std::fs::create_dir_all(path.parent()?).ok()?;
    lock(&path).ok()?
}
/// The same with the file at `path`, whose folder is there. `None`: another process holds it; an error: it cannot be
/// opened or locked at all, and waiting changes nothing.
pub fn lock(path: &Path) -> std::io::Result<Option<std::fs::File>> {
    let mut open = std::fs::OpenOptions::new();
    open.read(true).write(true).create(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600).custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    // Windows: no other process may open it while this one has it open
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        open.share_mode(0);
    }
    let f = match open.open(path) {
        Ok(f) => f,
        // ERROR_SHARING_VIOLATION
        Err(e) if cfg!(windows) && e.raw_os_error() == Some(32) => return Ok(None),
        Err(e) => return Err(e),
    };
    #[cfg(unix)]
    {
        use std::os::unix::io::AsRawFd;
        // SAFETY: flock on the descriptor of a file this function opened and keeps open
        if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } != 0 {
            let e = std::io::Error::last_os_error();
            return if e.kind() == std::io::ErrorKind::WouldBlock { Ok(None) } else { Err(e) };
        }
    }
    Ok(Some(f))
}

/// Whether an omher runs in this `home`: the one that does holds the run lock for its whole life. `None` when that cannot
/// be told. It makes no file, and asks for a shared lock that is let go at once, so two that ask do not see each other.
pub fn held(home: &Path) -> Option<bool> {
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
        open.share_mode(1); // others may read: only the holder, who shares nothing, is in the way
    }
    let f = match open.open(lock_path(home)) {
        Ok(f) => f,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Some(false),
        // Windows: ERROR_SHARING_VIOLATION
        Err(e) => return (cfg!(windows) && e.raw_os_error() == Some(32)).then_some(true),
    };
    #[cfg(unix)]
    {
        use std::os::unix::io::AsRawFd;
        // SAFETY: flock on the descriptor of a file this function opened and keeps open
        if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_SH | libc::LOCK_NB) } != 0 {
            return (std::io::Error::last_os_error().kind() == std::io::ErrorKind::WouldBlock).then_some(true);
        }
    }
    drop(f);
    Some(false)
}

/// [`take_lock`] at a start: tried again for a moment, as [`held`] may be asking just then.
fn take_lock_at_start(home: &Path) -> Option<std::fs::File> {
    take_lock_in_five(home, || std::thread::sleep(std::time::Duration::from_millis(10)))
}

/// Five tries at [`take_lock`], with `pause` between them (a test lets the asker go in it).
fn take_lock_in_five(home: &Path, mut pause: impl FnMut()) -> Option<std::fs::File> {
    (0..5).find_map(|i| {
        if i > 0 {
            pause();
        }
        take_lock(home)
    })
}

/// What the mark the last run left (`prev`, `None` after a clean end) says, and the mark this run (`version`,
/// started at `now`) writes. The earlier unclean ends and the last run's own start are kept when they are within
/// [`LOOP_WINDOW_MS`] of `now` (one from the future, a clock set back, counts as within); [`LOOP_ENDS`] of them is a
/// loop.
pub fn verdict(prev: Option<&Mark>, version: &str, now: u64) -> (LastEnd, Mark) {
    let Some(p) = prev else {
        return (LastEnd { launch: now, ..LastEnd::default() }, Mark { v: 1, version: version.to_string(), started: now, unclean: Vec::new() });
    };
    let mut ends: Vec<u64> = p.unclean.iter().copied().chain([p.started]).filter(|&t| now.saturating_sub(t) <= LOOP_WINDOW_MS).collect();
    ends.sort_unstable();
    ends.dedup();
    let ends = ends.split_off(ends.len().saturating_sub(KEEP_ENDS));
    let last = LastEnd { unclean: true, looped: ends.len() >= LOOP_ENDS, from: (p.version != version).then(|| p.version.clone()), launch: now };
    (last, Mark { v: 1, version: version.to_string(), started: now, unclean: ends })
}

/// Read the last run's mark in `home`, and write this run's: what the page is told. A mark that cannot be written
/// leaves no mark, so the next launch reads a clean end (never a question on doubt).
pub fn launch_in(home: &Path, version: &str, now: u64) -> (LastEnd, Mark) {
    let (last, mark) = verdict(read(home).as_ref(), version, now);
    if let Err(e) = write(home, &mark) {
        eprintln!("omher: {e}");
    }
    (last, mark)
}

struct Run {
    home: PathBuf,
    mark: Mark,
    /// The mark was removed by an orderly end (and is written again if that end is called off).
    ended: bool,
}

static RUN: Mutex<Option<Run>> = Mutex::new(None);
/// The owner's lock, held until the process ends.
static LOCK: Mutex<Option<std::fs::File>> = Mutex::new(None);
static LAST: OnceLock<LastEnd> = OnceLock::new();

fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64)
}

/// At start-up, before the main window is made: read the last run's mark and write this one's. Without a home
/// folder, or when another omher holds the lock, nothing is read, written or later removed, and the last end counts
/// as clean.
pub fn launched(home: Option<PathBuf>) {
    let now = now_ms();
    let Some((home, lock)) = home.and_then(|h| take_lock_at_start(&h).map(|l| (h, l))) else {
        let _ = LAST.set(LastEnd { launch: now, ..LastEnd::default() });
        return;
    };
    *LOCK.lock().unwrap_or_else(|e| e.into_inner()) = Some(lock);
    let (last, mark) = launch_in(&home, env!("CARGO_PKG_VERSION"), now);
    let _ = LAST.set(last);
    *RUN.lock().unwrap_or_else(|e| e.into_inner()) = Some(Run { home, mark, ended: false });
}

/// An orderly end: the mark goes, so the next launch restores as before. Idempotent.
pub fn ended_cleanly() {
    let mut run = RUN.lock().unwrap_or_else(|e| e.into_inner());
    let Some(run) = run.as_mut().filter(|r| !r.ended) else { return };
    run.ended = true;
    let _ = std::fs::remove_file(path(&run.home));
}

/// The end was called off (a cancelled Windows logoff, its time-to-live passing): omher runs on, so the mark is
/// written again as it was. Nothing happens unless [`ended_cleanly`] removed it.
pub fn running_again() {
    let mut run = RUN.lock().unwrap_or_else(|e| e.into_inner());
    let Some(run) = run.as_mut().filter(|r| r.ended) else { return };
    run.ended = false;
    if let Err(e) = write(&run.home, &run.mark) {
        eprintln!("omher: {e}");
    }
}

/// The main window's initialization script: `window.__OMHER_LAST_END__ = {unclean, loop, from, launch}`. Every value
/// is a boolean, a number or a checked version string, so the JSON is a safe script literal.
pub fn page_script() -> String {
    let last = LAST.get().cloned().unwrap_or_default();
    // and the TERMINALS rows whose programs kept running across Restart to update (keep.rs, rule 69)
    format!("window.__OMHER_LAST_END__ = {}; {}", serde_json::to_string(&last).unwrap_or_else(|_| "null".into()), crate::keep::page_script())
}

/// Wait up to `bound` for the run lock to be free (it is tried every 50 ms and let go again at once), so that
/// [`launched`] can take it: the take-back of rule 69 runs only in the omher holding it, and the old omher lets go of it
/// only as its process ends. Whether it was free in time.
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub fn wait_free(home: &Path, bound: std::time::Duration) -> bool {
    let until = std::time::Instant::now() + bound;
    loop {
        if take_lock(home).is_some() {
            return true;
        }
        if std::time::Instant::now() >= until {
            return false;
        }
        std::thread::sleep(std::time::Duration::from_millis(50));
    }
}

/// Whether this omher holds the run lock (the one omher that reads and writes the run mark).
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
pub fn holds_lock() -> bool {
    RUN.lock().unwrap_or_else(|e| e.into_inner()).is_some()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp_home(name: &str) -> PathBuf {
        let home = std::env::temp_dir().join(format!("omher-run-mark-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        std::fs::create_dir_all(&home).unwrap();
        home
    }

    /// Wait until `free`, within a generous bound. A lock is not always free the moment its file is dropped here: a
    /// process another test starts just then holds a copy of the descriptor until its own program runs.
    fn until(free: impl Fn() -> bool) {
        let end = std::time::Instant::now() + std::time::Duration::from_secs(30);
        while !free() {
            assert!(std::time::Instant::now() < end, "the lock was never let go");
            std::thread::sleep(std::time::Duration::from_millis(1));
        }
    }

    const MIN: u64 = 60 * 1000;

    /// Review K5: a start that finds a keeper's terminals waiting waits for the run lock the old omher still holds,
    /// and gives up after its bound when it is never let go.
    #[cfg(unix)]
    #[test]
    fn the_run_lock_is_waited_for_within_its_bound() {
        use std::time::{Duration, Instant};
        use std::sync::atomic::{AtomicBool, Ordering};
        use std::sync::Arc;
        let home = tmp_home("wait");
        let held = take_lock(&home).unwrap();
        let began = Instant::now();
        assert!(!wait_free(&home, Duration::from_millis(300)), "held throughout: not free");
        assert!(began.elapsed() >= Duration::from_millis(300), "it waited its whole bound");
        // let go a little later, on another thread; marked just before, so that a free lock can only follow it
        let released = Arc::new(AtomicBool::new(false));
        let release = {
            let released = released.clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(200));
                released.store(true, Ordering::SeqCst);
                drop(held);
            })
        };
        // a generous bound: it ends as soon as the lock is free, however slow the machine
        assert!(wait_free(&home, Duration::from_secs(30)), "let go within the bound: free");
        assert!(released.load(Ordering::SeqCst), "free only once it was let go");
        release.join().unwrap();
        until(|| take_lock(&home).is_some()); // and the start can take it
        let _ = std::fs::remove_dir_all(&home);
    }

    #[test]
    fn no_mark_is_a_clean_end_and_this_run_writes_its_own() {
        let home = tmp_home("clean");
        let (last, mark) = launch_in(&home, "1.2.3", 5 * MIN);
        assert_eq!(last, LastEnd { unclean: false, looped: false, from: None, launch: 5 * MIN });
        assert_eq!(read(&home), Some(mark.clone()));
        assert_eq!(mark, Mark { v: 1, version: "1.2.3".into(), started: 5 * MIN, unclean: vec![] });
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(path(&home)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        assert!(!home.join(".omher").join("running.json.tmp").exists());
    }

    #[test]
    fn a_mark_left_behind_is_an_unclean_end_and_two_close_together_a_loop() {
        let first = Mark { v: 1, version: "1.2.3".into(), started: 0, unclean: vec![] };
        // one unclean end: not a loop; the same version names no update
        let (last, mark) = verdict(Some(&first), "1.2.3", 3 * MIN);
        assert_eq!(last, LastEnd { unclean: true, looped: false, from: None, launch: 3 * MIN });
        assert_eq!(mark.unclean, vec![0]);
        // that run ends uncleanly too, within ten minutes of the first one's start: a loop
        let (last, mark) = verdict(Some(&mark), "1.2.3", 6 * MIN);
        assert!(last.unclean && last.looped);
        assert_eq!(mark.unclean, vec![0, 3 * MIN]);
        // the second one only after ten minutes: the first no longer counts
        let (last, mark) = verdict(Some(&Mark { v: 1, version: "1.2.3".into(), started: 3 * MIN, unclean: vec![0] }), "1.2.3", 11 * MIN);
        assert!(last.unclean && !last.looped);
        assert_eq!(mark.unclean, vec![3 * MIN]);
        // at most four earlier ends are kept
        let many = Mark { v: 1, version: "1.2.3".into(), started: 5 * MIN, unclean: vec![MIN, 2 * MIN, 3 * MIN, 4 * MIN] };
        assert_eq!(verdict(Some(&many), "1.2.3", 6 * MIN).1.unclean, vec![2 * MIN, 3 * MIN, 4 * MIN, 5 * MIN]);
        // a clean end in between: no mark, nothing counts
        assert_eq!(verdict(None, "1.2.3", 7 * MIN).0, LastEnd { launch: 7 * MIN, ..LastEnd::default() });
    }

    #[test]
    fn an_update_in_between_is_named() {
        let old = Mark { v: 1, version: "1.2.3".into(), started: 0, unclean: vec![] };
        assert_eq!(verdict(Some(&old), "1.3.0", MIN).0.from.as_deref(), Some("1.2.3"));
    }

    #[test]
    fn a_damaged_or_odd_mark_reads_as_a_clean_end() {
        let home = tmp_home("odd");
        let file = path(&home);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        let good = r#"{"v":1,"version":"1.2.3","started":1,"unclean":[]}"#;
        std::fs::write(&file, good).unwrap();
        assert!(read(&home).is_some());
        for bad in [
            "",
            "{",
            "null",
            r#"{"v":2,"version":"1.2.3","started":1,"unclean":[]}"#,
            r#"{"v":1,"version":"1.2.3","started":1,"unclean":[],"extra":true}"#,
            r#"{"v":1,"version":"1.2.3","started":"1","unclean":[]}"#,
            r#"{"v":1,"version":"</script>","started":1,"unclean":[]}"#,
            r#"{"v":1,"version":"1.2.3","started":1,"unclean":[1,2,3,4,5]}"#,
            r#"{"v":1,"version":"1.2.3","started":1}"#,
        ] {
            std::fs::write(&file, bad).unwrap();
            assert_eq!(read(&home), None, "{bad}");
            assert!(!launch_in(&home, "1.2.3", 9).0.unclean, "{bad}");
        }
        std::fs::write(&file, format!("{}{}", good, " ".repeat(MAX_FILE as usize))).unwrap();
        assert_eq!(read(&home), None, "over the size");
    }

    #[test]
    fn who_asks_whether_omher_runs_is_told_of_this_home_and_is_in_nobody_s_way() {
        let (home, other) = (tmp_home("held"), tmp_home("held-other"));
        assert_eq!(held(&home), Some(false));
        assert!(!lock_path(&home).exists(), "asking makes no file");
        let app = take_lock(&home).unwrap();
        assert_eq!((held(&home), held(&other)), (Some(true), Some(false)), "an omher in another home is not this one");
        drop(app);
        until(|| held(&home) == Some(false)); // the file stays, the lock does not
        assert!(lock_path(&home).exists());
        // one that asks at the very moment omher starts: the start gets its lock, and two that ask see no omher
        let asking = std::fs::File::open(lock_path(&home)).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::io::AsRawFd;
            // SAFETY: flock on the descriptor of a file opened here
            assert_eq!(unsafe { libc::flock(asking.as_raw_fd(), libc::LOCK_SH | libc::LOCK_NB) }, 0);
            assert_eq!(held(&home), Some(false));
            assert!(take_lock(&home).is_none());
        }
        // the asker goes only after the start's first try, so that try always meets it
        let (mut asking, mut pauses) = (Some(asking), 0);
        let lock = take_lock_in_five(&home, || {
            pauses += 1;
            drop(asking.take());
            until(|| take_lock(&home).is_some());
        });
        assert!(lock.is_some(), "the start gets its lock once the asker lets go");
        assert!(pauses > 0, "its first try met the asker");
        assert_eq!(held(&home), Some(true), "and it holds it");
        let began = std::time::Instant::now();
        assert!(take_lock_at_start(&home).is_none());
        assert!(began.elapsed() >= std::time::Duration::from_millis(40), "a start waits between its tries");
    }

    #[cfg(unix)]
    #[test]
    fn a_symlinked_mark_is_not_read() {
        let home = tmp_home("link");
        let real = home.join("real.json");
        std::fs::write(&real, r#"{"v":1,"version":"1.2.3","started":1,"unclean":[]}"#).unwrap();
        std::fs::create_dir_all(home.join(".omher")).unwrap();
        std::os::unix::fs::symlink(&real, path(&home)).unwrap();
        assert_eq!(read(&home), None);
    }

    #[test]
    fn the_page_script_holds_only_the_answer() {
        let s = format!("window.__OMHER_LAST_END__ = {};", serde_json::to_string(&LastEnd { unclean: true, looped: true, from: Some("0.9.1".into()), launch: 42 }).unwrap());
        assert_eq!(s, r#"window.__OMHER_LAST_END__ = {"unclean":true,"loop":true,"from":"0.9.1","launch":42};"#);
        assert!(page_script().starts_with("window.__OMHER_LAST_END__ = {"));
    }

    /// Run test `name` of this module again in a child process of this test binary, with `home` in its env.
    fn child(name: &str, home: &Path) -> std::process::ExitStatus {
        std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", &format!("run_mark::tests::{name}"), "--nocapture", "--test-threads=1"])
            .env("OMHER_RUN_MARK_CHILD", home)
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
            .unwrap()
    }

    #[test]
    fn a_killed_run_leaves_the_mark_and_an_orderly_end_removes_it() {
        if let Some(home) = std::env::var_os("OMHER_RUN_MARK_CHILD") {
            // the child: start as omher starts, then end as a crash does, without any exit path
            launched(Some(PathBuf::from(home)));
            std::process::abort();
        }
        let home = tmp_home("killed");
        assert!(!child("a_killed_run_leaves_the_mark_and_an_orderly_end_removes_it", &home).success());
        let (last, _) = launch_in(&home, env!("CARGO_PKG_VERSION"), now_ms());
        assert!(last.unclean, "a kill leaves the mark");
        assert!(!last.looped);
    }

    #[test]
    fn an_orderly_end_removes_the_mark_and_a_called_off_one_writes_it_again() {
        if let Some(home) = std::env::var_os("OMHER_RUN_MARK_CHILD") {
            let home = PathBuf::from(home);
            launched(Some(home.clone()));
            assert!(read(&home).is_some());
            // Windows' question, saved for, then cancelled: the mark is back as it was
            ended_cleanly();
            assert!(read(&home).is_none());
            running_again();
            assert!(read(&home).is_some());
            running_again();
            // the exit path (quit_cleanup), twice as two exit events would
            ended_cleanly();
            ended_cleanly();
            std::process::exit(if read(&home).is_none() { 0 } else { 3 });
        }
        let home = tmp_home("orderly");
        assert!(child("an_orderly_end_removes_the_mark_and_a_called_off_one_writes_it_again", &home).success());
        assert!(!path(&home).exists());
        assert!(!launch_in(&home, env!("CARGO_PKG_VERSION"), now_ms()).0.unclean, "the next launch restores as before");
    }

    #[test]
    fn a_second_omher_without_the_lock_reads_a_clean_end_and_touches_nothing() {
        if let Some(home) = std::env::var_os("OMHER_RUN_MARK_CHILD") {
            // the child: a second omher while the first holds the lock
            let home = PathBuf::from(home);
            launched(Some(home.clone()));
            let unclean = LAST.get().is_some_and(|l| l.unclean);
            ended_cleanly();
            running_again();
            let kept = read(&home).is_some_and(|m| m.started == 7);
            std::process::exit(match (unclean, kept) {
                (false, true) => 0,
                (true, _) => 4,
                (false, false) => 5,
            });
        }
        let home = tmp_home("second");
        let live = Mark { v: 1, version: "1.2.3".into(), started: 7, unclean: vec![] };
        write(&home, &live).unwrap();
        // the first omher: it holds the lock and its mark says it runs
        let first = take_lock(&home).expect("the first takes the lock");
        assert_eq!(child("a_second_omher_without_the_lock_reads_a_clean_end_and_touches_nothing", &home).code(), Some(0), "the second reads clean and keeps the first's mark");
        assert_eq!(read(&home), Some(live.clone()));
        // once the first is gone (as a crash would leave it), the next omher takes the lock and reads the unclean end
        drop(first);
        assert_eq!(child("a_second_omher_without_the_lock_reads_a_clean_end_and_touches_nothing", &home).code(), Some(4));
    }

    #[cfg(unix)]
    #[test]
    fn a_fifo_or_a_link_swapped_in_is_never_waited_on_or_followed() {
        let home = tmp_home("fifo");
        std::fs::create_dir_all(home.join(".omher")).unwrap();
        let c = std::ffi::CString::new(path(&home).as_os_str().as_encoded_bytes()).unwrap();
        // SAFETY: mkfifo on a path this test owns
        assert_eq!(unsafe { libc::mkfifo(c.as_ptr(), 0o600) }, 0);
        let (tx, rx) = std::sync::mpsc::channel();
        let h = home.clone();
        std::thread::spawn(move || tx.send(read(&h)).unwrap());
        assert_eq!(rx.recv_timeout(std::time::Duration::from_secs(2)), Ok(None), "a FIFO reads as no mark, at once");
        // the open itself refuses a link (the look by name is checked in a_symlinked_mark_is_not_read)
        std::fs::remove_file(path(&home)).unwrap();
        let real = home.join("real.json");
        std::fs::write(&real, r#"{"v":1,"version":"1.2.3","started":1,"unclean":[]}"#).unwrap();
        std::os::unix::fs::symlink(&real, path(&home)).unwrap();
        let mut open = std::fs::OpenOptions::new();
        use std::os::unix::fs::OpenOptionsExt;
        open.read(true).custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);
        assert!(open.open(path(&home)).is_err());
        let src = include_str!("run_mark.rs");
        let read_fn = &src[src.find("pub fn read(home: &Path)").unwrap()..];
        let read_fn = &read_fn[..read_fn.find("\n}\n").unwrap()];
        assert!(read_fn.contains("open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);"));
        assert!(read_fn.contains("f.metadata().ok().filter(|m| m.is_file() && m.len() <= MAX_FILE)?;"));
    }

    /// Restart to update on macOS and Linux: the install returns and the page relaunches through the process plugin,
    /// whose `restart` is `AppHandle::request_restart` (tauri-plugin-process 2.4.0): an exit request, then
    /// `RunEvent::Exit`, so quit_cleanup clears the mark there too. On Windows quit_cleanup runs before the install.
    #[test]
    fn restart_to_update_ends_through_the_exit_path() {
        let updates = include_str!("updates.rs").replace("\r\n", "\n");
        assert!(updates.contains("let stopped = cfg!(windows);\n    if stopped {\n        crate::window_state::flush(&app);\n        crate::quit_cleanup(&app);"));
        let updater = include_str!("../../src/sidebar/updater.ts");
        assert!(updater.contains("const { relaunch } = await import(\"@tauri-apps/plugin-process\");"));
        let lib = include_str!("lib.rs");
        assert!(lib.contains(".plugin(tauri_plugin_process::init())"));
        let lock = include_str!("../Cargo.lock").replace("\r\n", "\n");
        assert!(lock.contains("name = \"tauri-plugin-process\"\nversion = \"2.4.0\""), "a new tauri-plugin-process: check its restart still goes through RunEvent::Exit");
    }

    /// Every orderly end takes one of the clearing calls: the one exit path every quit runs, and Windows' session-end
    /// question once the page saved for it; a called-off end writes the mark again. The mark is written before the
    /// window that reads it is made.
    #[test]
    fn every_orderly_end_clears_the_mark() {
        let lib = include_str!("lib.rs").replace("\r\n", "\n");
        let cleanup = &lib[lib.find("pub(crate) fn quit_cleanup<").unwrap()..];
        let cleanup = &cleanup[..cleanup.find("\n}\n").unwrap()];
        assert!(cleanup.contains("run_mark::ended_cleanly();"), "quit_cleanup clears the mark");
        // quit_cleanup is what RunEvent::Exit runs, and what Windows' Restart to update runs before its installer
        let exit = &lib[lib.find("if let RunEvent::Exit = event {").unwrap()..];
        assert!(exit[..exit.find("\n        }\n").unwrap()].contains("quit_cleanup(handle);"));
        let updates = include_str!("updates.rs").replace("\r\n", "\n");
        assert!(updates.contains("crate::quit_cleanup("), "Windows' Restart to update runs the exit path's cleanup");
        let setup = &lib[lib.find(".setup(|app| {").unwrap()..];
        let marked = setup.find("run_mark::launched(user_home().ok());").expect("the mark is written at start-up");
        assert!(marked < setup.find("window_state::make_main(").unwrap(), "before the window that reads it");
        let end = include_str!("session_end.rs").replace("\r\n", "\n");
        let save_then_end = &end[end.find("Action::SaveThenEnd => {").unwrap()..];
        let save_then_end = &save_then_end[..save_then_end.find("Action::SaveOnly").unwrap()];
        assert!(save_then_end.contains("if save_now(app) {\n                crate::run_mark::ended_cleanly();"), "Windows' question, once saved for");
        let resumed = &end[end.find("fn resumed<R: Runtime>").unwrap()..];
        assert!(resumed[..resumed.find("\n}\n").unwrap()].contains("crate::run_mark::running_again();"), "a called-off end");
        let state = include_str!("window_state.rs").replace("\r\n", "\n");
        assert_eq!(state.matches(".initialization_script(crate::run_mark::page_script())").count(), 2, "both ways the window is made");
    }
}
