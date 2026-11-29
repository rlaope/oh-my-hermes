//! The session is ending: omher is quitting, or the operating system is ending the person's session (Windows logoff,
//! restart or shutdown; a macOS or Linux quit). From the moment that is known until omher is gone, two things must
//! hold:
//!
//! 1. What comes back after the restart is what omher showed before its terminals were torn down. The page keeps the
//!    resume snapshot and the terminal history (resumeBoot.ts, term/history.ts), so the shell asks it to save once,
//!    now, while the terminals' programs still run, and from then on the page's automatic saves (the 400 ms debounce,
//!    the 30-s history tick, the unload listeners) write nothing: at a Windows logoff the programs in the terminals
//!    are killed before omher is, and a save after that would record them as ended, so they would come back ended
//!    instead of resuming.
//! 2. omher starts no new program. Its periodic work (Tasks' `gh` / `glab` reads, account probes, peer reconnects,
//!    the bridge's restart of rule 7) would otherwise start children as the desktop goes away, and on Windows each
//!    start that fails then puts up "The application was unable to start correctly (0xc0000142)". Every place in the
//!    shell that starts a process asks [`may_start`] first; the test at the end of this file lists them all, so a new
//!    one cannot be added without the gate.
//!
//! The state is one [`Ending`], armed by the Windows end-session query (a hidden window of omher's own, below, because
//! Tauri's window library does not report it), by Tauri's exit request (the tray's Quit, the updater's restart, the
//! last window closing) and by Tauri's exit (⌘Q and a macOS logout, which reach the app only as its exit). A cancelled
//! logoff clears it, and it clears itself after [`TTL`] so a cancel omher never heard cannot freeze it for good.
//!
//! What Tauri's libraries deliver (tao 0.37.2, tauri-runtime-wry 2.12.3, tauri 2.12.5):
//! - Windows: tao's hidden thread-event-target window is a real top-level window and gets the end-session messages.
//!   It leaves `WM_QUERYENDSESSION` to `DefWindowProcW` (event_loop.rs:2338, "We don't process `WM_QUERYENDSESSION`
//!   yet"), so nothing reaches the app while the panes are still alive. On `WM_ENDSESSION` with TRUE it raises
//!   `LoopDestroyed` (Tauri's `RunEvent::Exit`) and calls `std::process::exit(0)` (event_loop.rs:2340-2352); a FALSE
//!   one (cancelled) is ignored. So omher's own window below answers the query and the cancel.
//! - macOS: tao's app delegate implements `applicationWillTerminate:` only (app_delegate.rs:62, 131), which raises
//!   `LoopDestroyed`; ⌘Q (the menu's predefined Quit) and a logout's quit request arrive only as `RunEvent::Exit`, on
//!   the main thread, when the page can no longer answer. The page's last debounced save there is from live state
//!   (on macOS the terminals' programs are omher's children and outlive nothing), so the exit only arms the state.
//! - All systems: `RunEvent::ExitRequested` comes from `AppHandle::exit` (tray Quit, `code: Some(0)`), from
//!   `request_restart` (the updater, `RESTART_EXIT_CODE`, which cannot be prevented, tauri app.rs:88-94) and from the
//!   last window being destroyed (`code: None`), tauri-runtime-wry lib.rs:4262 and 4302. Only the tray Quit is held
//!   back for the page's save.
//! - Linux: nothing reports a session's end; a logout that ends omher's display connection ends it without either.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Condvar, Mutex};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, Runtime};

/// The page's event: `{ending, ttlMs, save?}` (see [`Notice`]).
pub const EVENT: &str = "session-ending";
/// How long the state stays up without a confirmation or a cancel.
pub const TTL: Duration = Duration::from_secs(120);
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

/// What a Windows end-session message asks of omher.
#[cfg_attr(not(windows), allow(dead_code))] // read by Windows' window and the tests only
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    /// `WM_QUERYENDSESSION`, the session is ending: save while the terminals still run, then hold everything.
    SaveThenEnd,
    /// `WM_QUERYENDSESSION` with `ENDSESSION_CLOSEAPP`: an installer closes only omher. Save; nothing is held, since
    /// omher may be asked to stay.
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

/// When the state was armed (`None`: it is down), and the page's saves: the last one asked for and the last one done.
pub struct Ending {
    state: Mutex<State>,
    saved: Condvar,
}

struct State {
    since: Option<Instant>,
    /// Bumped by each arm and clear, so a time-to-live timer of an earlier arm does nothing.
    generation: u64,
    asked: u64,
    done: u64,
}

impl Ending {
    pub const fn new() -> Ending {
        Ending { state: Mutex::new(State { since: None, generation: 0, asked: 0, done: 0 }), saved: Condvar::new() }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Up from `now` for [`TTL`] (again, when it already was); its generation, for [`Ending::expire`].
    pub fn arm(&self, now: Instant) -> u64 {
        let mut s = self.lock();
        s.since = Some(now);
        s.generation += 1;
        s.generation
    }

    /// Down; whether it was up.
    pub fn clear(&self, now: Instant) -> bool {
        let mut s = self.lock();
        let was = s.since.is_some_and(|t| up(t, now));
        s.since = None;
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
        s.generation += 1;
        true
    }

    /// How long it stays up from `now`; `None` while it is down.
    pub fn left(&self, now: Instant) -> Option<Duration> {
        let since = self.lock().since?;
        up(since, now).then(|| TTL - now.duration_since(since))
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

fn up(since: Instant, now: Instant) -> bool {
    now.saturating_duration_since(since) < TTL
}

/// omher's one state.
static ENDING: Ending = Ending::new();

/// Every process start in the shell asks this first: `Err` while omher is quitting or the session is ending.
pub fn may_start() -> Result<(), String> {
    ENDING.may_start(Instant::now())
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

/// Up, the bridge held (no restart; `stop_bridge`: the running one stopped too), and a timer that brings it all down
/// again after [`TTL`].
fn arm<R: Runtime>(app: &AppHandle<R>, stop_bridge: bool) {
    let generation = ENDING.arm(Instant::now());
    if let Some(shell) = app.try_state::<crate::Shell>() {
        shell.bridge.end_began(stop_bridge);
    }
    let app = app.clone();
    let _ = std::thread::Builder::new().name("omher-session-end-ttl".into()).spawn(move || {
        std::thread::sleep(TTL);
        if ENDING.expire(generation) {
            eprintln!("omher: the session end was neither confirmed nor cancelled; carrying on");
            resumed(&app);
        }
    });
}

/// Down again (a cancelled logoff, the time-to-live): the bridge may start again and the page saves once.
fn resumed<R: Runtime>(app: &AppHandle<R>) {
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
            // the gate first, so nothing starts while the page saves; the page stops its own saves after this one
            arm(app, false);
            if !save_now(app) {
                eprintln!("omher: the page did not save within {} s of the session end", SAVE_WAIT.as_secs());
            }
            // Windows ends the bridge anyway; stopped now, its Python starts no git or hermes in the gap
            if let Some(shell) = app.try_state::<crate::Shell>() {
                shell.bridge.end_began(true);
            }
        }
        Action::SaveOnly => {
            let _ = save_now(app);
        }
        Action::Cancelled => {
            if ENDING.clear(Instant::now()) {
                resumed(app);
            }
        }
        Action::Confirmed => {
            arm(app, true);
            let _ = app.emit(EVENT, notice(None));
        }
        Action::None => {}
    }
}

/// The tray's Quit has been asked once and saved for.
static QUIT_SAVED: AtomicBool = AtomicBool::new(false);

/// Tauri's `ExitRequested`: true when the exit must wait (the caller prevents it; a thread exits with `code` once the
/// page saved or [`SAVE_WAIT`] passed). Only an explicit exit with a code other than the restart's waits, and only
/// once; every exit request arms the state.
pub fn exit_requested<R: Runtime>(app: &AppHandle<R>, code: Option<i32>) -> bool {
    let already = ENDING.is_up(Instant::now());
    let wait = matches!(code, Some(c) if c != tauri::RESTART_EXIT_CODE) && !already && !QUIT_SAVED.swap(true, Ordering::SeqCst);
    arm(app, false);
    let Some(code) = code.filter(|_| wait) else { return false };
    let app = app.clone();
    std::thread::spawn(move || {
        let _ = save_now(&app);
        app.exit(code);
    });
    true
}

/// Tauri's `Exit` (every quit ends here, ⌘Q and a macOS logout only here): nothing new starts during the teardown.
pub fn exiting() {
    ENDING.arm(Instant::now());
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

/// Windows: before anything else in `main`, so every child inherits it. A program that fails to start shows no
/// critical-error box ("unable to start correctly (0xc0000142)" from a child started as the session ends);
/// `SEM_NOGPFAULTERRORBOX` is deliberately not set, because it would also hide the crash dialog of a program the
/// person runs in a terminal.
#[cfg(windows)]
pub fn fail_critical_errors() {
    const SEM_FAILCRITICALERRORS: u32 = 0x0001;
    #[link(name = "kernel32")]
    extern "system" {
        fn SetErrorMode(mode: u32) -> u32;
    }
    // SAFETY: SetErrorMode only sets this process's error mode; the first call reads the old one to keep its flags
    unsafe {
        let old = SetErrorMode(SEM_FAILCRITICALERRORS);
        SetErrorMode(old | SEM_FAILCRITICALERRORS);
    }
}

/// Windows: a hidden top-level window on its own thread hears `WM_QUERYENDSESSION` and `WM_ENDSESSION` (a
/// message-only window would not: they go to top-level windows) and hands each to [`on_action`].
#[cfg(windows)]
pub fn listen(app: AppHandle<tauri::Wry>) {
    win::listen(Box::new(move |action| on_action(&app, action)));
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
        let first = e.arm(t0);
        assert!(e.is_up(t0 + Duration::from_secs(119)));
        assert_eq!(e.may_start(t0 + Duration::from_secs(1)), Err(QUITTING.to_string()));
        assert_eq!(e.left(t0 + Duration::from_secs(20)), Some(Duration::from_secs(100)));
        // a missed cancel does not hold forever
        assert!(!e.is_up(t0 + TTL));
        assert!(e.may_start(t0 + TTL).is_ok());
        // armed again (the confirmation): the first arm's timer does nothing, the second one's ends it
        let second = e.arm(t0 + Duration::from_secs(60));
        assert!(!e.expire(first));
        assert!(e.is_up(t0 + Duration::from_secs(150)));
        assert!(e.expire(second));
        assert!(!e.is_up(t0 + Duration::from_secs(61)));
        assert!(!e.expire(second), "once");
        // a cancel
        e.arm(t0);
        assert!(e.clear(t0 + Duration::from_secs(1)));
        assert!(!e.is_up(t0 + Duration::from_secs(1)));
        assert!(!e.clear(t0 + Duration::from_secs(2)), "it was already down");
        // a cancel after the time-to-live: it was no longer up
        e.arm(t0);
        assert!(!e.clear(t0 + TTL));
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
        ("dsh_chat.rs", "command_with", Site::Gated),
        ("folder_open.rs", "open_terminal", Site::Gated),
        ("hermes_auth.rs", "open", Site::Gated),
        ("peers.rs", "spawn_ssh", Site::Gated),
        ("program_resume.rs", "exec_command", Site::Allowed("`omher --resume-exec`: a separate omher process a restored Shell row's own shell runs when the person presses Resume, replacing itself with the program; the app never runs it, and that shell's pty was started through spawn_cmd_with, which asks the gate")),
        ("sessions.rs", "command_for", Site::Builder(&["spawn_cmd_with"])),
        ("sessions.rs", "spawn_cmd_with", Site::Gated),
        ("setup.rs", "run_install", Site::Gated),
        ("tasks.rs", "run_full", Site::Gated),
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
        let words = ["Command::new(", "CommandBuilder::new(", "CommandBuilder::from_argv(", "open::commands(", pty];
        let dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut found: Vec<(String, String)> = Vec::new();
        let mut files: Vec<_> = std::fs::read_dir(&dir).unwrap().map(|e| e.unwrap().path()).filter(|p| p.extension().is_some_and(|x| x == "rs")).collect();
        files.sort();
        for path in &files {
            let file = path.file_name().unwrap().to_string_lossy().to_string();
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
