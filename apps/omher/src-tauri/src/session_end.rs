//! The session is ending: omher is quitting, or the operating system is ending the person's session (Windows logoff,
//! restart or shutdown; a macOS logout, restart or shutdown). From the moment that is known until omher is gone, two
//! things must hold:
//!
//! 1. What comes back after the restart is what omher showed before its terminals were torn down. The page keeps the
//!    resume snapshot and the terminal history (resumeBoot.ts, term/history.ts), so the shell asks it to save once,
//!    now, while the terminals' programs still run, and from then on the page's automatic saves (the 400 ms debounce,
//!    the 30-s history tick, the unload listeners) write nothing: at a Windows logoff the programs in the terminals
//!    are killed before omher is, and a save after that would record them as ended, so they would come back ended
//!    instead of resuming. The tray's Quit and Restart to update start the same way ([`quit_and_save`]).
//! 2. omher starts no new program. Its periodic work (Tasks' `gh` / `glab` reads, account probes, peer reconnects,
//!    the bridge's restart of rule 7) would otherwise start children as the desktop goes away, and on Windows each
//!    start that fails then puts up "The application was unable to start correctly (0xc0000142)". Every place in the
//!    shell that starts a process asks [`may_start`] first; the test at the end of this file lists them all, so a new
//!    one cannot be added without the gate. What starts after the gate is up, by design: the installer of an update
//!    (Restart to update, and the Later one at the person's own quit) and omher's own relaunch after an update.
//!
//! The state is one [`Ending`], armed by the Windows end-session query (a hidden window of omher's own, below, because
//! Tauri's window library does not report it), by Tauri's exit request (the tray's Quit, the updater's restart, the
//! last window closing), by Restart to update and by Tauri's exit (⌘Q and a macOS logout, which reach the app only as
//! its exit). A cancelled logoff clears it, and it clears itself after its time-to-live ([`ttl_for`]) so a cancel
//! omher never heard cannot freeze it for good.
//!
//! It also records whether the end came from the operating system rather than from the person ([`ended_by_os`]): an
//! update the person chose Later for installs at their next explicit quit (rule 20), never as the session goes away,
//! where the installer would be killed halfway or start beside another one. What tells the two apart:
//! - Windows: the end-session query, its confirmation and an installer's close request (`ENDSESSION_CLOSEAPP`) are
//!   the operating system; a cancel clears it.
//! - macOS: AppKit posts `NSWorkspaceWillPowerOffNotification` when the person has asked to log out, restart or shut
//!   down, before any app is asked to quit; omher observes it from start-up ([`listen`], main thread) and records the
//!   end as the system's. ⌘Q, the menu's Quit, the tray's Quit and the Dock's Quit post nothing. (The quit Apple event
//!   itself cannot tell: measured on macOS, Tauri's exit runs after AppKit has finished handling it, so no event is
//!   current there, with or without its `why?` reason.) A logout another app then cancels posts no cancel; the record
//!   lapses after [`OS_TTL`], so until then a Later update waits for the next launch, the safe side.
//! - Linux: nothing reports a session's end (below), and a logout ends omher by `SIGTERM` or the loss of its display
//!   without Tauri's exit, so the exit path, and the install with it, never runs then. Every exit omher sees there is
//!   one it made itself (the tray's Quit, a window close that quits), so it is read as the person's.
//!
//! What Tauri's libraries deliver (tao 0.37.2, tauri-runtime-wry 2.12.3, tauri 2.12.5):
//! - Windows: tao's hidden thread-event-target window is a real top-level window and gets the end-session messages.
//!   It leaves `WM_QUERYENDSESSION` to `DefWindowProcW` (event_loop.rs:2338, "We don't process `WM_QUERYENDSESSION`
//!   yet"), so nothing reaches the app while the panes are still alive. On `WM_ENDSESSION` with TRUE it raises
//!   `LoopDestroyed` (Tauri's `RunEvent::Exit`) and calls `std::process::exit(0)` (event_loop.rs:2340-2352); a FALSE
//!   one (cancelled) is ignored. So omher's own window below answers the query and the cancel. The query reaches
//!   every top-level window before any `WM_ENDSESSION` is sent, so the record is in place before tao's exit.
//! - macOS: tao's app delegate implements `applicationWillTerminate:` only (app_delegate.rs:62, 131), which raises
//!   `LoopDestroyed`; ⌘Q (the menu's predefined Quit) and a logout's quit request arrive only as `RunEvent::Exit`, on
//!   the main thread, when the page can no longer answer. The page's last debounced save there is from live state
//!   (on macOS the terminals' programs are omher's children and outlive nothing), so the exit only arms the state.
//! - All systems: `RunEvent::ExitRequested` comes from `AppHandle::exit` (tray Quit, `code: Some(0)`), from
//!   `request_restart` (the updater, `RESTART_EXIT_CODE`, which cannot be prevented, tauri app.rs:88-94) and from the
//!   last window being destroyed (`code: None`), tauri-runtime-wry lib.rs:4262 and 4302. Only the tray Quit is held
//!   back for the page's save; Restart to update saved before it installed (`updates::update_install`).
//! - Linux: tao's GTK loop raises `LoopDestroyed` only when the app itself asks to exit (event_loop.rs:1080-1160); a
//!   logout that ends omher's display connection or sends `SIGTERM` ends it without either.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, Runtime};

/// The page's event: `{ending, ttlMs, save?}` (see [`Notice`]).
pub const EVENT: &str = "session-ending";
/// How long the state stays up after a quit without the process ending.
pub const TTL: Duration = Duration::from_secs(120);
/// How long it stays up while the operating system's question whether the session may end is neither confirmed nor
/// cancelled: Windows' "apps are preventing shutdown" screen waits for the person, who may be away for long, and a
/// gate that reopened then would restart the bridge and resume the autosaves just before the forced end. Windows
/// sends the cancel to every app that was asked, so this bound is only for a cancel omher never heard.
pub const OS_TTL: Duration = Duration::from_secs(30 * 60);
/// How long the shell waits for the page's save before it answers Windows (which lists an app as "preventing
/// shutdown" after about 5 s) or lets a Quit go on.
pub const SAVE_WAIT: Duration = Duration::from_secs(3);
/// What a refused start says.
pub const QUITTING: &str = "omher is quitting, so it starts nothing new";

#[cfg_attr(not(windows), allow(dead_code))] // read by Windows' window and the tests only
const WM_QUERYENDSESSION: u32 = 0x0011;
#[cfg_attr(not(windows), allow(dead_code))] // read by Windows' window and the tests only
const WM_ENDSESSION: u32 = 0x0016;
/// `lParam` of both messages: the restart manager (an installer) closes only this app; the session goes on.
#[cfg_attr(not(windows), allow(dead_code))] // read by Windows' window and the tests only
const ENDSESSION_CLOSEAPP: isize = 0x0000_0001;

/// What armed the state: the person's quit, or the operating system ending the session.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Cause {
    Quit,
    Os,
}

/// The time-to-live of an arm: longer while an end the operating system asked for is unanswered (`os`).
pub fn ttl_for(os: bool) -> Duration {
    if os {
        OS_TTL
    } else {
        TTL
    }
}

/// What a Windows end-session message asks of omher.
#[cfg_attr(not(windows), allow(dead_code))] // read by Windows' window and the tests only
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    /// `WM_QUERYENDSESSION`, the session is ending: save while the terminals still run, then hold everything.
    SaveThenEnd,
    /// `WM_QUERYENDSESSION` with `ENDSESSION_CLOSEAPP`: an installer closes only omher. Save and record that the
    /// operating system asked (no update installs as omher closes); nothing is held, since omher may be asked to stay.
    SaveOnly,
    /// `WM_ENDSESSION` with FALSE: the logoff was cancelled. Everything starts and saves again.
    Cancelled,
    /// `WM_ENDSESSION` with TRUE: it goes ahead; the state is armed again (a fresh [`TTL`]).
    Confirmed,
    /// Any other message.
    None,
}

/// The [`Action`] for one window message.
#[cfg_attr(not(windows), allow(dead_code))] // read by Windows' window and the tests only
pub fn on_message(msg: u32, wparam: usize, lparam: isize) -> Action {
    match msg {
        WM_QUERYENDSESSION if lparam & ENDSESSION_CLOSEAPP != 0 => Action::SaveOnly,
        WM_QUERYENDSESSION => Action::SaveThenEnd,
        WM_ENDSESSION if wparam == 0 => Action::Cancelled,
        WM_ENDSESSION => Action::Confirmed,
        _ => Action::None,
    }
}

/// When the state was armed (`None`: it is down) and for how long, whether the operating system asked for the end,
/// and the page's saves: the last one asked for and the last one done.
pub struct Ending {
    state: Mutex<State>,
    saved: Condvar,
}

struct State {
    since: Option<Instant>,
    ttl: Duration,
    /// The operating system asked for the end (and has not cancelled it) until this time.
    os_until: Option<Instant>,
    /// Bumped by each arm and clear, so a time-to-live timer of an earlier arm does nothing.
    generation: u64,
    asked: u64,
    done: u64,
}

impl Ending {
    pub const fn new() -> Ending {
        Ending { state: Mutex::new(State { since: None, ttl: TTL, os_until: None, generation: 0, asked: 0, done: 0 }), saved: Condvar::new() }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Up from `now` (again, when it already was), for [`ttl_for`] of whether the operating system's end is pending;
    /// its generation, for [`Ending::expire`], and its time-to-live.
    pub fn arm(&self, now: Instant, cause: Cause) -> (u64, Duration) {
        let mut s = self.lock();
        if cause == Cause::Os {
            s.os_until = Some(now + OS_TTL);
        }
        s.since = Some(now);
        s.ttl = ttl_for(s.os_until.is_some_and(|t| now < t));
        s.generation += 1;
        (s.generation, s.ttl)
    }

    /// The operating system asked whether omher may end (an installer closing only omher), without arming the gate.
    pub fn os_asked(&self, now: Instant) {
        self.lock().os_until = Some(now + OS_TTL);
    }

    /// Whether the end now is one the operating system asked for (not cancelled, within [`OS_TTL`]).
    pub fn by_os(&self, now: Instant) -> bool {
        self.lock().os_until.is_some_and(|t| now < t)
    }

    /// Down, and no end of the operating system's pending; whether it was up.
    pub fn clear(&self, now: Instant) -> bool {
        let mut s = self.lock();
        let was = s.since.is_some_and(|t| now.saturating_duration_since(t) < s.ttl);
        s.since = None;
        s.os_until = None;
        s.generation += 1;
        was
    }

    /// The time-to-live of arm `generation` ran out: down, unless it was armed again or cleared meanwhile; whether it
    /// came down now.
    pub fn expire(&self, generation: u64) -> bool {
        let mut s = self.lock();
        if s.generation != generation || s.since.is_none() {
            return false;
        }
        s.since = None;
        s.os_until = None;
        s.generation += 1;
        true
    }

    /// How long it stays up from `now`; `None` while it is down.
    pub fn left(&self, now: Instant) -> Option<Duration> {
        let s = self.lock();
        let since = s.since?;
        let gone = now.saturating_duration_since(since);
        (gone < s.ttl).then(|| s.ttl - gone)
    }

    pub fn is_up(&self, now: Instant) -> bool {
        self.left(now).is_some()
    }

    /// The gate every process start asks: refused while the state is up.
    pub fn may_start(&self, now: Instant) -> Result<(), String> {
        if self.is_up(now) {
            Err(QUITTING.to_string())
        } else {
            Ok(())
        }
    }

    /// A new save asked of the page: its number, which the page sends back once it saved.
    pub fn ask_save(&self) -> u64 {
        let mut s = self.lock();
        s.asked += 1;
        s.asked
    }

    /// The page saved for save `n`.
    pub fn saved(&self, n: u64) {
        let mut s = self.lock();
        if n <= s.asked && n > s.done {
            s.done = n;
        }
        drop(s);
        self.saved.notify_all();
    }

    /// Wait until the page saved for save `n` or `deadline` passed; whether it saved.
    pub fn wait_saved(&self, n: u64, deadline: Instant) -> bool {
        let mut s = self.lock();
        loop {
            if s.done >= n {
                return true;
            }
            let now = Instant::now();
            if now >= deadline {
                return false;
            }
            s = self.saved.wait_timeout(s, deadline - now).unwrap_or_else(|e| e.into_inner()).0;
        }
    }
}

impl Default for Ending {
    fn default() -> Self {
        Ending::new()
    }
}

/// omher's one state.
static ENDING: Ending = Ending::new();

/// Every process start in the shell asks this first: `Err` while omher is quitting or the session is ending.
pub fn may_start() -> Result<(), String> {
    ENDING.may_start(Instant::now())
}

/// Whether the end under way is the operating system's (a logoff, restart or shutdown, an installer closing omher)
/// rather than the person's quit: then no update installs as omher exits (`updates::Updates::install_at_quit`).
pub fn ended_by_os() -> bool {
    ENDING.by_os(Instant::now())
}

/// What the page hears ([`EVENT`]) and reads ([`session_end_state`]).
#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Notice {
    /// automatic saves stop while this is true
    pub ending: bool,
    /// how long it stays true without another notice (0 when it is false)
    pub ttl_ms: u64,
    /// save now (before stopping the automatic saves), then call `session_end_saved` with this number
    #[serde(skip_serializing_if = "Option::is_none")]
    pub save: Option<u64>,
}

fn notice(save: Option<u64>) -> Notice {
    let left = ENDING.left(Instant::now());
    Notice { ending: left.is_some(), ttl_ms: left.map_or(0, |d| d.as_millis() as u64), save }
}

/// Up, the bridge held (no restart; `stop_bridge`: the running one stopped too), the quiet error mode on Windows, and a
/// timer that brings it all down again after its time-to-live.
fn arm<R: Runtime>(app: &AppHandle<R>, cause: Cause, stop_bridge: bool) {
    let (generation, ttl) = ENDING.arm(Instant::now(), cause);
    quiet_errors(true);
    if let Some(shell) = app.try_state::<crate::Shell>() {
        shell.bridge.end_began(stop_bridge);
        // a peer's forwards stop as the session end begins (rule 63); a click opens one again
        shell.peers.forwards.stop_all();
    }
    let app = app.clone();
    let _ = std::thread::Builder::new().name("omher-session-end-ttl".into()).spawn(move || {
        std::thread::sleep(ttl);
        if ENDING.expire(generation) {
            eprintln!("omher: the session end was neither confirmed nor cancelled; carrying on");
            resumed(&app);
        }
    });
}

/// Down again (a cancelled logoff, the time-to-live, a failed Restart to update): the bridge may start again, the
/// error mode is the default again and the page saves once.
fn resumed<R: Runtime>(app: &AppHandle<R>) {
    quiet_errors(false);
    // omher runs on: it says so again for the next launch (run_mark.rs)
    crate::run_mark::running_again();
    if let Some(shell) = app.try_state::<crate::Shell>() {
        shell.bridge.end_cleared();
    }
    let _ = app.emit(EVENT, notice(None));
}

/// Ask the page to save and wait at most [`SAVE_WAIT`] for it; whether it saved in time.
fn save_now<R: Runtime>(app: &AppHandle<R>) -> bool {
    let n = ENDING.ask_save();
    if app.emit(EVENT, notice(Some(n))).is_err() {
        return false;
    }
    ENDING.wait_saved(n, Instant::now() + SAVE_WAIT)
}

/// A Windows end-session message, on the window's own thread (blocks it for at most [`SAVE_WAIT`]). Built on every
/// system so it is type-checked everywhere; only Windows' window calls it.
#[cfg_attr(not(windows), allow(dead_code))]
pub fn on_action<R: Runtime>(app: &AppHandle<R>, action: Action) {
    match action {
        Action::SaveThenEnd => {
            // the gate first, so nothing starts while the page saves; the page stops its own saves before this one
            arm(app, Cause::Os, false);
            if save_now(app) {
                crate::run_mark::ended_cleanly();
            } else {
                eprintln!("omher: the page did not save within {} s of the session end", SAVE_WAIT.as_secs());
            }
            // Windows ends the bridge anyway; stopped now, its Python starts no git or hermes in the gap
            if let Some(shell) = app.try_state::<crate::Shell>() {
                shell.bridge.end_began(true);
            }
        }
        Action::SaveOnly => {
            ENDING.os_asked(Instant::now());
            let _ = save_now(app);
        }
        Action::Cancelled => {
            if ENDING.clear(Instant::now()) {
                resumed(app);
            }
        }
        Action::Confirmed => {
            arm(app, Cause::Os, true);
            let _ = app.emit(EVENT, notice(None));
        }
        Action::None => {}
    }
}

/// The tray's Quit has been asked once and saved for.
static QUIT_SAVED: AtomicBool = AtomicBool::new(false);

/// The start of a quit the person asked for, the tray's Quit and Restart to update alike: nothing new starts from here,
/// the page is told and saves the resume snapshot and the terminal history once while the terminals still run, and the
/// caller waits at most [`SAVE_WAIT`] for it (blocks; never on the main thread). Whether the page saved in time.
pub fn quit_and_save<R: Runtime>(app: &AppHandle<R>) -> bool {
    arm(app, Cause::Quit, false);
    save_now(app)
}

/// A Restart to update whose install failed where omher still runs (macOS, Linux): the quit it began is over, unless
/// the operating system is ending the session meanwhile.
pub fn quit_called_off<R: Runtime>(app: &AppHandle<R>) {
    let now = Instant::now();
    if !ENDING.by_os(now) && ENDING.clear(now) {
        resumed(app);
    }
}

/// Tauri's `ExitRequested`: true when the exit must wait (the caller prevents it; a thread exits with `code` once the
/// page saved or [`SAVE_WAIT`] passed). Only an explicit exit with a code other than the restart's waits, and only
/// once; every exit request arms the state.
pub fn exit_requested<R: Runtime>(app: &AppHandle<R>, code: Option<i32>) -> bool {
    let already = ENDING.is_up(Instant::now());
    let wait = matches!(code, Some(c) if c != tauri::RESTART_EXIT_CODE) && !crate::remote_web::is_headless() && !already && !QUIT_SAVED.swap(true, Ordering::SeqCst);
    let Some(code) = code.filter(|_| wait) else {
        arm(app, Cause::Quit, false);
        return false;
    };
    let app = app.clone();
    std::thread::spawn(move || {
        let _ = quit_and_save(&app);
        app.exit(code);
    });
    true
}

/// Tauri's `Exit` (every quit ends here, ⌘Q and a macOS logout only here): nothing new starts during the teardown.
/// Whether the end is the system's was recorded before (Windows' window, macOS's power-off notification).
pub fn exiting() {
    ENDING.arm(Instant::now(), Cause::Quit);
    quiet_errors(true);
}

/// macOS: the person asked to log out, restart or shut down (`NSWorkspaceWillPowerOffNotification`).
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
fn powering_off() {
    ENDING.os_asked(Instant::now());
}

/// Windows: the error mode that hides the "unable to start correctly" box of a program that fails to start, from
/// `old` and whether the session is ending (`quiet`). Only omher's own helpers start while it is set (every pty start
/// is refused by then), so the programs the person runs in a terminal keep the default and their own dialogs.
#[cfg_attr(not(windows), allow(dead_code))]
pub fn error_mode(old: u32, quiet: bool) -> u32 {
    const SEM_FAILCRITICALERRORS: u32 = 0x0001;
    if quiet {
        old | SEM_FAILCRITICALERRORS
    } else {
        old & !SEM_FAILCRITICALERRORS
    }
}

/// Windows: set or drop `SEM_FAILCRITICALERRORS` for this process (its children inherit the mode at their start).
/// `SEM_NOGPFAULTERRORBOX` is never set: it would also hide a crash dialog.
fn quiet_errors(quiet: bool) {
    #[cfg(windows)]
    {
        #[link(name = "kernel32")]
        extern "system" {
            fn GetErrorMode() -> u32;
            fn SetErrorMode(mode: u32) -> u32;
        }
        // SAFETY: both only read or set this process's error mode; the other flags it holds are kept
        unsafe {
            SetErrorMode(error_mode(GetErrorMode(), quiet));
        }
    }
    #[cfg(not(windows))]
    let _ = quiet;
}

/// The page asks at start whether the session is ending (a reload during it).
#[tauri::command]
pub fn session_end_state() -> Notice {
    notice(None)
}

/// The page saved for save `n`.
#[tauri::command]
pub fn session_end_saved(n: u64) {
    ENDING.saved(n);
}

/// Windows: a hidden top-level window on its own thread hears `WM_QUERYENDSESSION` and `WM_ENDSESSION` (a
/// message-only window would not: they go to top-level windows) and hands each to [`on_action`].
#[cfg(windows)]
pub fn listen(app: AppHandle<tauri::Wry>) {
    win::listen(Box::new(move |action| on_action(&app, action)));
}

/// macOS: hear `NSWorkspaceWillPowerOffNotification` for the life of the process. Call once, on the main thread
/// (Tauri's setup), since AppKit posts workspace notifications there.
#[cfg(target_os = "macos")]
pub fn listen() {
    mac::listen();
}

#[cfg(target_os = "macos")]
mod mac {
    use std::ffi::{c_char, c_void};

    type Id = *mut c_void;
    type Sel = *const c_void;

    #[link(name = "objc")]
    extern "C" {
        fn objc_getClass(name: *const c_char) -> Id;
        fn objc_allocateClassPair(superclass: Id, name: *const c_char, extra: usize) -> Id;
        fn objc_registerClassPair(class: Id);
        fn class_addMethod(class: Id, name: Sel, imp: *const c_void, types: *const c_char) -> bool;
        fn sel_registerName(name: *const c_char) -> Sel;
        fn objc_msgSend();
    }
    #[link(name = "AppKit", kind = "framework")]
    extern "C" {
        static NSWorkspaceWillPowerOffNotification: Id;
    }

    /// The observer's one method: `-omherWillPowerOff:(NSNotification *)note`.
    extern "C" fn will_power_off(_this: Id, _cmd: Sel, _note: Id) {
        // nothing may unwind into AppKit
        let _ = std::panic::catch_unwind(super::powering_off);
    }

    pub fn listen() {
        // SAFETY: plain Objective-C runtime calls. Each objc_msgSend is cast to the exact signature of the method it
        // sends (`+alloc`, `-init`, `+sharedWorkspace` and `-notificationCenter` take nothing and return an object;
        // `-addObserver:selector:name:object:` takes an object, a selector, a string and nil and returns nothing).
        // A nil receiver answers nil to the object-returning ones (Objective-C's rule on arm64 and x86_64), and each
        // result is checked before it is used. The observer is never released: it lives as long as the process.
        unsafe {
            let class = objc_allocateClassPair(objc_getClass(c"NSObject".as_ptr()), c"OmherPowerOffObserver".as_ptr(), 0);
            if class.is_null() {
                return; // registered already
            }
            let sel = sel_registerName(c"omherWillPowerOff:".as_ptr());
            if !class_addMethod(class, sel, will_power_off as *const c_void, c"v@:@".as_ptr()) {
                return;
            }
            objc_registerClassPair(class);
            let obj: unsafe extern "C" fn(Id, Sel) -> Id = std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
            let add: unsafe extern "C" fn(Id, Sel, Id, Sel, Id, Id) = std::mem::transmute(objc_msgSend as unsafe extern "C" fn());
            let observer = obj(obj(class, sel_registerName(c"alloc".as_ptr())), sel_registerName(c"init".as_ptr()));
            let workspace = obj(objc_getClass(c"NSWorkspace".as_ptr()), sel_registerName(c"sharedWorkspace".as_ptr()));
            let center = obj(workspace, sel_registerName(c"notificationCenter".as_ptr()));
            let name = NSWorkspaceWillPowerOffNotification;
            if observer.is_null() || center.is_null() || name.is_null() {
                return;
            }
            add(center, sel_registerName(c"addObserver:selector:name:object:".as_ptr()), observer, sel, name, std::ptr::null_mut());
        }
    }
}

#[cfg(windows)]
mod win {
    use std::ffi::c_void;
    use std::sync::OnceLock;

    use super::{on_message, Action, WM_ENDSESSION, WM_QUERYENDSESSION};

    type Hwnd = *mut c_void;
    type WndProc = unsafe extern "system" fn(Hwnd, u32, usize, isize) -> isize;

    #[repr(C)]
    struct WndClassW {
        style: u32,
        wnd_proc: Option<WndProc>,
        cls_extra: i32,
        wnd_extra: i32,
        instance: *mut c_void,
        icon: *mut c_void,
        cursor: *mut c_void,
        background: *mut c_void,
        menu_name: *const u16,
        class_name: *const u16,
    }

    /// `MSG`, with room to spare at the end.
    #[repr(C)]
    struct Msg {
        hwnd: Hwnd,
        message: u32,
        wparam: usize,
        lparam: isize,
        time: u32,
        pt: [i32; 2],
        private: u32,
    }

    #[link(name = "user32")]
    extern "system" {
        fn RegisterClassW(class: *const WndClassW) -> u16;
        #[allow(clippy::too_many_arguments)]
        fn CreateWindowExW(ex_style: u32, class: *const u16, name: *const u16, style: u32, x: i32, y: i32, w: i32, h: i32, parent: Hwnd, menu: *mut c_void, instance: *mut c_void, param: *const c_void) -> Hwnd;
        fn GetMessageW(msg: *mut Msg, hwnd: Hwnd, min: u32, max: u32) -> i32;
        fn DispatchMessageW(msg: *const Msg) -> isize;
        fn DefWindowProcW(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn GetModuleHandleW(name: *const u16) -> *mut c_void;
    }

    const WS_EX_TOOLWINDOW: u32 = 0x0000_0080;

    static HANDLER: OnceLock<Box<dyn Fn(Action) + Send + Sync>> = OnceLock::new();

    unsafe extern "system" fn window_proc(hwnd: Hwnd, msg: u32, wparam: usize, lparam: isize) -> isize {
        let action = on_message(msg, wparam, lparam);
        if action != Action::None {
            if let Some(handle) = HANDLER.get() {
                // a panic must not cross into Windows
                let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| handle(action)));
            }
        }
        match msg {
            // never hold the session up: TRUE to the query, 0 to the end
            WM_QUERYENDSESSION => 1,
            WM_ENDSESSION => 0,
            _ => DefWindowProcW(hwnd, msg, wparam, lparam),
        }
    }

    pub fn listen(handler: Box<dyn Fn(Action) + Send + Sync>) {
        if HANDLER.set(handler).is_err() {
            return;
        }
        let _ = std::thread::Builder::new().name("omher-session-end".into()).spawn(|| {
            let name: Vec<u16> = "omher session end\0".encode_utf16().collect();
            // SAFETY: plain Win32 calls with pointers into `name` and `class`, which outlive the loop on this thread
            unsafe {
                let instance = GetModuleHandleW(std::ptr::null());
                let class = WndClassW {
                    style: 0,
                    wnd_proc: Some(window_proc),
                    cls_extra: 0,
                    wnd_extra: 0,
                    instance,
                    icon: std::ptr::null_mut(),
                    cursor: std::ptr::null_mut(),
                    background: std::ptr::null_mut(),
                    menu_name: std::ptr::null(),
                    class_name: name.as_ptr(),
                };
                if RegisterClassW(&class) == 0 {
                    eprintln!("omher: no session-end window (RegisterClassW failed)");
                    return;
                }
                // top-level (no parent), never shown, kept out of the taskbar and Alt+Tab
                let hwnd = CreateWindowExW(WS_EX_TOOLWINDOW, name.as_ptr(), name.as_ptr(), 0, 0, 0, 0, 0, std::ptr::null_mut(), std::ptr::null_mut(), instance, std::ptr::null());
                if hwnd.is_null() {
                    eprintln!("omher: no session-end window (CreateWindowExW failed)");
                    return;
                }
                let mut msg: Msg = std::mem::zeroed();
                while GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) > 0 {
                    DispatchMessageW(&msg);
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_end_session_message_has_its_action() {
        assert_eq!(on_message(WM_QUERYENDSESSION, 0, 0), Action::SaveThenEnd);
        // ENDSESSION_LOGOFF (0x8000_0000) and ENDSESSION_CRITICAL (0x4000_0000) end the session as well
        assert_eq!(on_message(WM_QUERYENDSESSION, 0, 0x8000_0000_u32 as i32 as isize), Action::SaveThenEnd);
        assert_eq!(on_message(WM_QUERYENDSESSION, 0, 0x4000_0000), Action::SaveThenEnd);
        assert_eq!(on_message(WM_QUERYENDSESSION, 0, ENDSESSION_CLOSEAPP), Action::SaveOnly);
        assert_eq!(on_message(WM_ENDSESSION, 0, 0), Action::Cancelled);
        assert_eq!(on_message(WM_ENDSESSION, 1, 0), Action::Confirmed);
        assert_eq!(on_message(WM_ENDSESSION, 1, ENDSESSION_CLOSEAPP), Action::Confirmed);
        assert_eq!(on_message(0x0010 /* WM_CLOSE */, 0, 0), Action::None);
    }

    #[test]
    fn the_state_holds_for_its_time_to_live_and_a_cancel_or_expiry_ends_it() {
        let e = Ending::new();
        let t0 = Instant::now();
        assert!(!e.is_up(t0));
        assert!(e.may_start(t0).is_ok());
        let (first, ttl) = e.arm(t0, Cause::Quit);
        assert_eq!(ttl, TTL);
        assert!(e.is_up(t0 + Duration::from_secs(119)));
        assert_eq!(e.may_start(t0 + Duration::from_secs(1)), Err(QUITTING.to_string()));
        assert_eq!(e.left(t0 + Duration::from_secs(20)), Some(Duration::from_secs(100)));
        // a missed cancel does not hold forever
        assert!(!e.is_up(t0 + TTL));
        assert!(e.may_start(t0 + TTL).is_ok());
        // armed again (the confirmation): the first arm's timer does nothing, the second one's ends it
        let (second, _) = e.arm(t0 + Duration::from_secs(60), Cause::Quit);
        assert!(!e.expire(first));
        assert!(e.is_up(t0 + Duration::from_secs(150)));
        assert!(e.expire(second));
        assert!(!e.is_up(t0 + Duration::from_secs(61)));
        assert!(!e.expire(second), "once");
        // a cancel
        e.arm(t0, Cause::Quit);
        assert!(e.clear(t0 + Duration::from_secs(1)));
        assert!(!e.is_up(t0 + Duration::from_secs(1)));
        assert!(!e.clear(t0 + Duration::from_secs(2)), "it was already down");
        // a cancel after the time-to-live: it was no longer up
        e.arm(t0, Cause::Quit);
        assert!(!e.clear(t0 + TTL));
    }

    #[test]
    fn an_unanswered_end_session_query_holds_longer_than_a_quit() {
        assert_eq!(ttl_for(false), TTL);
        assert_eq!(ttl_for(true), OS_TTL);
        assert_eq!(OS_TTL, Duration::from_secs(30 * 60));
        let e = Ending::new();
        let t0 = Instant::now();
        // Windows' query, then the person leaves "apps are preventing shutdown" up for more than two minutes
        let (_, ttl) = e.arm(t0, Cause::Os);
        assert_eq!(ttl, OS_TTL);
        assert!(e.is_up(t0 + Duration::from_secs(10 * 60)), "the gate stays shut while the question is unanswered");
        assert!(e.may_start(t0 + Duration::from_secs(10 * 60)).is_err());
        assert!(!e.is_up(t0 + OS_TTL), "a cancel never heard still cannot hold it for good");
        // a quit begun while the question is pending keeps the longer bound; a cancel ends both
        let (_, ttl) = e.arm(t0 + Duration::from_secs(5), Cause::Quit);
        assert_eq!(ttl, OS_TTL);
        assert!(e.clear(t0 + Duration::from_secs(6)));
        let (_, ttl) = e.arm(t0 + Duration::from_secs(7), Cause::Quit);
        assert_eq!(ttl, TTL, "after the cancel a quit is a plain quit again");
    }

    #[test]
    fn only_the_operating_systems_end_is_recorded_as_its_own() {
        let e = Ending::new();
        let t0 = Instant::now();
        // the person's quit (tray Quit, Restart to update, ⌘Q): Later's update installs
        e.arm(t0, Cause::Quit);
        assert!(!e.by_os(t0));
        // Windows' query or its confirmation: it does not
        e.arm(t0, Cause::Os);
        assert!(e.by_os(t0 + Duration::from_secs(1)));
        // Tauri's exit arms again as a quit (tao's WM_ENDSESSION exit): still the operating system's
        e.arm(t0 + Duration::from_secs(2), Cause::Quit);
        assert!(e.by_os(t0 + Duration::from_secs(2)));
        // a cancelled logoff: the person's next quit installs again
        e.clear(t0 + Duration::from_secs(3));
        assert!(!e.by_os(t0 + Duration::from_secs(3)));
        // an installer closing only omher asks without arming the gate
        e.os_asked(t0);
        assert!(e.by_os(t0 + Duration::from_secs(1)) && !e.is_up(t0 + Duration::from_secs(1)));
        assert!(!e.by_os(t0 + OS_TTL), "an ask never followed up does not hold for good");
        // the time-to-live of an end the system asked for ends the record too
        let (g, _) = e.arm(t0, Cause::Os);
        assert!(e.expire(g));
        assert!(!e.by_os(t0 + Duration::from_secs(1)));
    }

    #[test]
    fn a_macos_power_off_is_recorded_as_the_systems_end_and_a_plain_quit_is_not() {
        let me = include_str!("session_end.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        // the notification's handler records the system's end; Tauri's exit itself arms only a quit
        let off = &me[me.find("fn powering_off()").unwrap()..];
        assert!(off[..off.find("\n}\n").unwrap()].contains("ENDING.os_asked(Instant::now());"));
        let exit = &me[me.find("pub fn exiting()").unwrap()..];
        assert!(exit[..exit.find("\n}\n").unwrap()].contains("ENDING.arm(Instant::now(), Cause::Quit);"));
        assert!(me.contains("static NSWorkspaceWillPowerOffNotification: Id;"));
        assert!(me.contains("let _ = std::panic::catch_unwind(super::powering_off);"));
        // lib.rs listens from setup, on the main thread
        let lib = include_str!("lib.rs").replace("\r\n", "\n");
        assert!(lib.contains("#[cfg(target_os = \"macos\")]\n            session_end::listen();"));
    }

    #[test]
    fn the_quiet_error_mode_is_set_only_while_the_session_ends() {
        const SEM_FAILCRITICALERRORS: u32 = 0x0001;
        const SEM_NOOPENFILEERRORBOX: u32 = 0x8000;
        assert_eq!(error_mode(0, true), SEM_FAILCRITICALERRORS);
        assert_eq!(error_mode(SEM_NOOPENFILEERRORBOX, true), SEM_NOOPENFILEERRORBOX | SEM_FAILCRITICALERRORS);
        assert_eq!(error_mode(SEM_NOOPENFILEERRORBOX | SEM_FAILCRITICALERRORS, false), SEM_NOOPENFILEERRORBOX);
        assert_eq!(error_mode(0, false), 0);
        // nothing sets it at start any more: a terminal's programs inherit the default mode and keep their own dialogs
        let main = include_str!("main.rs");
        assert!(!main.contains("SetErrorMode") && !main.contains("fail_critical_errors"));
        let me = include_str!("session_end.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        let arm = &me[me.find("fn arm<R: Runtime>").unwrap()..];
        assert!(arm[..arm.find("\n}\n").unwrap()].contains("quiet_errors(true);"));
        let back = &me[me.find("fn resumed<R: Runtime>").unwrap()..];
        assert!(back[..back.find("\n}\n").unwrap()].contains("quiet_errors(false);"));
    }

    #[test]
    fn the_save_wait_ends_at_the_pages_answer_or_the_deadline() {
        let e = std::sync::Arc::new(Ending::new());
        // no answer: false once the deadline passed, not before
        let n = e.ask_save();
        let start = Instant::now();
        assert!(!e.wait_saved(n, start + Duration::from_millis(80)));
        assert!(start.elapsed() >= Duration::from_millis(80));
        // an answer to an earlier save does not count for a later one; the right answer ends the wait at once
        let m = e.ask_save();
        e.saved(n);
        let (e2, answer) = (std::sync::Arc::clone(&e), m);
        let t = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(30));
            e2.saved(answer);
        });
        let start = Instant::now();
        assert!(e.wait_saved(m, start + SAVE_WAIT));
        assert!(start.elapsed() < SAVE_WAIT);
        t.join().unwrap();
        // an answer to a save never asked for is ignored
        e.saved(m + 5);
        assert!(!e.wait_saved(m + 1, Instant::now()));
        assert_eq!(SAVE_WAIT, Duration::from_secs(3), "Windows lists an app as preventing shutdown at about 5 s");
        assert_eq!(TTL, Duration::from_secs(120));
    }

    #[test]
    fn the_page_hears_whether_to_stop_saving_and_which_save_to_answer() {
        let n = Notice { ending: true, ttl_ms: 120_000, save: Some(3) };
        assert_eq!(serde_json::to_value(&n).unwrap(), serde_json::json!({"ending": true, "ttlMs": 120000, "save": 3}));
        let n = Notice { ending: false, ttl_ms: 0, save: None };
        assert_eq!(serde_json::to_value(&n).unwrap(), serde_json::json!({"ending": false, "ttlMs": 0}));
    }

    /// How a place that builds a process is covered.
    #[derive(Debug)]
    enum Site {
        /// the function asks the gate before it builds or starts the process
        Gated,
        /// the function only builds the command; these functions of the same file start it, and each asks the gate
        Builder(&'static [&'static str]),
        /// not gated, and why
        Allowed(&'static str),
    }

    /// Every function in the shell's production code that builds a process (file, function, how it is covered).
    const SPAWNS: &[(&str, &str, Site)] = &[
        ("accounts.rs", "command", Site::Builder(&["run_to_end", "spawn"])),
        ("agent_chat.rs", "command_for", Site::Gated),
        ("agent_state.rs", "run_list", Site::Gated),
        ("appimage.rs", "open", Site::Gated),
        ("bridge.rs", "launch", Site::Gated),
        ("claude_usage.rs", "run_user", Site::Allowed("the status line relay: an omher process Claude Code starts, not the app, and it holds no state that ends")),
        ("cli.rs", "open_url", Site::Allowed("`omher open`: a separate omher process a person or an agent runs from a shell, not the app; it hands one checked `omher://terminal/<id>` URL to the OS opener and holds no state that ends")),
        ("conv_move.rs", "run_ssh", Site::Gated),
        ("daemon.rs", "ensure_running", Site::Gated),
        ("daemon.rs", "spawn", Site::Gated),
        ("dsh_chat.rs", "command_with", Site::Gated),
        ("file_links.rs", "open_link", Site::Gated),
        ("folder_open.rs", "open_terminal", Site::Gated),
        ("folder_open.rs", "reveal", Site::Gated),
        ("forward.rs", "read_config", Site::Gated),
        ("forward.rs", "spawn_forward", Site::Gated),
        ("hermes_auth.rs", "open_terminal", Site::Gated),
        ("hermes_auth.rs", "run_pool", Site::Gated),
        ("keep.rs", "start", Site::Gated),
        ("lib.rs", "open_media", Site::Gated),
        ("lib.rs", "system_open_url", Site::Gated),
        ("peers.rs", "spawn_ssh", Site::Gated),
        ("ports.rs", "run", Site::Gated),
        ("program_resume.rs", "exec_command", Site::Allowed("`omher --resume-exec`: a separate omher process a restored Shell row's own shell runs when the person presses Resume, replacing itself with the program; the app never runs it, and that shell's pty was started through spawn_cmd_with, which asks the gate")),
        ("rterm.rs", "run_ssh_once", Site::Gated),
        ("sessions.rs", "command_for", Site::Builder(&["spawn_cmd_with"])),
        ("sessions.rs", "spawn_cmd_with", Site::Gated),
        ("setup.rs", "run_install", Site::Gated),
        ("tailscale.rs", "run", Site::Gated),
        ("tasks.rs", "run_full", Site::Gated),
        ("user_device.rs", "run_exec", Site::Gated),
        ("worktrees.rs", "run_git", Site::Gated),
        ("wsl.rs", "build_wsl_command", Site::Gated),
    ];

    const GATE: &str = "session_end::may_start()";

    /// The text before the file's test module, from the `#[cfg(test)]` that opens its attributes (a Windows checkout
    /// has CRLF line ends).
    fn production(text: &str) -> String {
        let text = text.replace("\r\n", "\n");
        match text.find("\nmod tests {").and_then(|m| text[..m].rfind("#[cfg(test)]")) {
            Some(at) => text[..at].to_string(),
            None => text,
        }
    }

    /// The files that `lib` (lib.rs) compiles into test builds only: their one `mod` line stands under a `cfg` that
    /// needs `test`. The app never has them, so what they start asks no gate.
    fn test_only(lib: &str) -> Vec<String> {
        let lib = lib.replace("\r\n", "\n");
        let re = regex::Regex::new(r"(?m)^#\[cfg\((?:test|all\(test, \w+\))\)\]\nmod (\w+);$").unwrap();
        re.captures_iter(&lib).filter(|c| lib.matches(&format!("mod {};", &c[1])).count() == 1).map(|c| format!("{}.rs", &c[1])).collect()
    }

    #[test]
    fn only_a_module_that_needs_a_test_build_is_test_only() {
        assert_eq!(test_only("#[cfg(test)]\nmod a;\n#[cfg(all(test, unix))]\r\nmod b;\r\n"), ["a.rs", "b.rs"]);
        for app in ["mod a;", "#[cfg(unix)]\nmod a;", "#[cfg(any(test, unix))]\nmod a;", "#[cfg(not(test))]\nmod a;", "#[cfg(test)]\nmod b {}\nmod a;", "#[cfg(test)]\nmod a;\n#[cfg(not(test))]\nmod a;"] {
            assert!(test_only(app).is_empty(), "{app}");
        }
        assert_eq!(test_only(include_str!("lib.rs")), ["pty_bench.rs", "ssh_bench.rs", "test_program.rs"]);
    }

    /// `(offset, name)` of each `fn` in `src`.
    fn fns(src: &str) -> Vec<(usize, String)> {
        let re = regex::Regex::new(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)").unwrap();
        re.captures_iter(src).map(|c| (c.get(0).unwrap().start(), c[1].to_string())).collect()
    }

    /// The body of function `name` in `src`: from its `fn` to the next `fn` at the same or a lower indent.
    fn body<'a>(src: &'a str, name: &str) -> Option<&'a str> {
        let all = fns(src);
        let i = all.iter().position(|(_, n)| n == name)?;
        let start = all[i].0;
        let indent = |at: usize| at - src[..at].rfind('\n').map_or(0, |n| n + 1);
        let end = all[i + 1..].iter().find(|(at, _)| indent(*at) <= indent(start)).map_or(src.len(), |(at, _)| *at);
        Some(&src[start..end])
    }

    #[test]
    fn every_process_the_shell_builds_asks_the_gate() {
        // the words that build a process (one is written in pieces, so the boundary test's count of it stays honest)
        let pty = concat!("spawn", "_command(");
        // the opener plugin starts `/usr/bin/open` on macOS and the handler ShellExecute picks on Windows
        let opener = ["tauri_plugin_opener::open_url(", "tauri_plugin_opener::open_path(", "tauri_plugin_opener::reveal_item_in_dir("];
        let words = ["Command::new(", "CommandBuilder::new(", "CommandBuilder::from_argv(", "open::commands(", pty, opener[0], opener[1], opener[2]];
        let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut found: Vec<(String, String)> = Vec::new();
        let mut files: Vec<_> = std::fs::read_dir(&dir).unwrap().map(|e| e.unwrap().path()).filter(|p| p.extension().is_some_and(|x| x == "rs")).collect();
        files.sort();
        let test_only = test_only(include_str!("lib.rs"));
        for path in &files {
            let file = path.file_name().unwrap().to_string_lossy().to_string();
            if test_only.contains(&file) {
                continue;
            }
            let src = production(&std::fs::read_to_string(path).unwrap());
            let all = fns(&src);
            for word in words {
                for (at, _) in src.match_indices(word) {
                    let line_start = src[..at].rfind('\n').map_or(0, |n| n + 1);
                    if src[line_start..at].trim_start().starts_with("//") {
                        continue;
                    }
                    let owner = all.iter().rev().find(|(f, _)| *f < at).map(|(_, n)| n.clone()).unwrap_or_default();
                    let key = (file.clone(), owner);
                    if !found.contains(&key) {
                        found.push(key);
                    }
                }
            }
        }
        found.sort();
        let mut listed: Vec<(String, String)> = SPAWNS.iter().map(|(f, n, _)| (f.to_string(), n.to_string())).collect();
        listed.sort();
        assert_eq!(found, listed, "a function that builds a process is missing from SPAWNS (or one listed there is gone)");
        for (file, name, site) in SPAWNS {
            let src = production(&std::fs::read_to_string(dir.join(file)).unwrap());
            let own = body(&src, name).unwrap_or_else(|| panic!("{file}: no fn {name}"));
            match site {
                Site::Gated => assert!(own.contains(GATE), "{file}: {name} starts a process without asking {GATE}"),
                Site::Builder(starters) => {
                    assert!(!own.contains(".spawn()") && !own.contains(".output()"), "{file}: {name} is listed as a builder but starts the process");
                    for s in *starters {
                        let b = body(&src, s).unwrap_or_else(|| panic!("{file}: no fn {s}"));
                        assert!(b.contains(GATE), "{file}: {s} starts what {name} builds without asking {GATE}");
                    }
                }
                Site::Allowed(why) => assert!(!why.is_empty()),
            }
        }
    }
}
