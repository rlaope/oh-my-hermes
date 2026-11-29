//! The main window opens where and how big it was left (BOUNDARY rule 36).
//!
//! What is kept is one file, `~/.omher/window.json`, which only this module writes:
//! `{"v":1,"x":…,"y":…,"width":…,"height":…,"scale":…,"maximized":…,"fullscreen":…}`. Numbers and two flags,
//! nothing about what the window shows. It is checked on every read (a symlink, a file over 4 KiB, bad JSON, another
//! version, a wrong type, an unknown key or any number out of range reads as no file), and no file means the window
//! the config describes, as before.
//!
//! The window is MADE from the saved frame (tauri.conf.json has `"create": false`; `make_main` builds it in setup),
//! never made at the default and moved afterwards: a move after creation clips a size meant for a large display to
//! the display the window was created on, fixes the backing scale to that display, and shows a jump.
//!
//! Units. Sizes are logical pixels plus the scale factor they were measured at, so moving between a Retina and a
//! non-Retina display neither shrinks nor grows the window. The position is in the desktop's own units: on macOS and
//! Linux the desktop is laid out in logical pixels (each display's physical rectangle is its logical one times its
//! own scale, so physical positions of two displays with different scales are not one space), on Windows in
//! physical pixels. The corner is the frame's top-left (`outer_position`) everywhere, the corner the window is made
//! at: Windows and Linux create the window there, and on macOS Tauri moves the new window's frame to the builder's
//! position right after making it. So a restart does not drift by the title bar.
//!
//! A saved position is used only when the window's centre lies on a display connected now. The centre, not the
//! top-left corner: a window pushed against a display's edge sits a pixel or two off it, and testing the corner
//! would throw that position away. Otherwise the size is kept, fitted to the main display's work area, and the
//! window is centred there.
//!
//! Saving waits until a move or resize has settled (`SETTLE`), and is done once more when the window closes or hides
//! (`CloseRequested`, before tray.rs hides it) and when omher quits. A minimised window saves nothing; a maximised or
//! full-screen one keeps its last ordinary frame and saves only the flag, so it comes back maximised and un-maximises
//! to that frame. Full screen is put back on Windows and Linux; on macOS it is its own Space, which a window should
//! enter on the person's press rather than at launch, so there the window comes back at its ordinary frame.
//!
//! Wayland: a client can neither read nor set its window's position, so there only the size and the flags are kept
//! and the compositor places the window.

use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, Runtime, WebviewWindowBuilder, WindowEvent};

/// The file is about a hundred bytes; anything larger is not one omher wrote.
pub const MAX_FILE: u64 = 4096;
/// How long a move or resize must have been quiet before the frame is saved.
pub const SETTLE: Duration = Duration::from_millis(500);
/// The largest side or coordinate a saved frame may hold (well past any display today).
const MAX_SIDE: f64 = 32768.0;
const MAX_COORD: f64 = 1_000_000.0;
/// Full screen is put back at launch off macOS only (see the module comment).
const RESTORE_FULLSCREEN: bool = !cfg!(target_os = "macos");

// ---------------------------------------------------------------------------------------------
// The file
// ---------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Saved {
    pub v: u32,
    /// The saved corner in desktop units; both absent where the position cannot be read (Wayland).
    #[serde(default)]
    pub x: Option<f64>,
    #[serde(default)]
    pub y: Option<f64>,
    /// Logical pixels.
    pub width: f64,
    pub height: f64,
    /// The window's scale factor when it was measured.
    pub scale: f64,
    pub maximized: bool,
    pub fullscreen: bool,
}

impl Saved {
    pub fn valid(&self) -> bool {
        let side = |v: f64| v.is_finite() && (1.0..=MAX_SIDE).contains(&v);
        let coord = |v: Option<f64>| v.is_none_or(|v| v.is_finite() && v.abs() <= MAX_COORD);
        self.v == 1
            && side(self.width)
            && side(self.height)
            && self.scale.is_finite()
            && (0.25..=8.0).contains(&self.scale)
            && coord(self.x)
            && coord(self.y)
            && self.x.is_some() == self.y.is_some()
    }
}

pub fn path(home: &Path) -> PathBuf {
    home.join(".omher").join("window.json")
}

/// The saved frame, or `None` (the default window) when the file is missing, a symlink or not a plain file, larger
/// than [`MAX_FILE`], not JSON, or fails any check.
pub fn read(home: &Path) -> Option<Saved> {
    let path = path(home);
    let meta = std::fs::symlink_metadata(&path).ok()?;
    if !meta.file_type().is_file() || meta.len() > MAX_FILE {
        return None;
    }
    let mut text = String::new();
    std::fs::File::open(&path).ok()?.take(MAX_FILE + 1).read_to_string(&mut text).ok()?;
    if text.len() as u64 > MAX_FILE {
        return None;
    }
    parse(&text)
}

pub fn parse(text: &str) -> Option<Saved> {
    serde_json::from_str::<Saved>(text).ok().filter(Saved::valid)
}

/// Write the frame (checked again) through a new temp file in the same folder, owner-only on Unix.
pub fn write(home: &Path, saved: &Saved) -> Result<(), String> {
    use std::io::Write;
    if !saved.valid() {
        return Err("not a window frame".into());
    }
    let path = path(home);
    let dir = path.parent().ok_or("no folder for window.json")?;
    std::fs::create_dir_all(dir).map_err(|e| format!("could not make {}: {e}", dir.display()))?;
    let body = serde_json::to_string(saved).map_err(|e| e.to_string())? + "\n";
    let tmp = dir.join("window.json.tmp");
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
    })
}

// ---------------------------------------------------------------------------------------------
// Where the window opens
// ---------------------------------------------------------------------------------------------

/// The desktop's coordinate space: logical pixels (macOS, Linux) or physical pixels (Windows).
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Units {
    Logical,
    Physical,
}

impl Units {
    pub const HERE: Units = if cfg!(windows) { Units::Physical } else { Units::Logical };

    /// Desktop units per logical pixel at `scale`.
    fn per_logical(self, scale: f64) -> f64 {
        match self {
            Units::Logical => 1.0,
            Units::Physical => scale,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Rect {
    fn contains(&self, x: f64, y: f64) -> bool {
        x >= self.x && x < self.x + self.w && y >= self.y && y < self.y + self.h
    }
}

/// A connected display, in desktop units.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Screen {
    pub rect: Rect,
    pub work: Rect,
    pub scale: f64,
}

impl Screen {
    /// A display from what Tauri reports, all in physical pixels: its rectangle, its work area and its scale.
    pub fn from_physical(units: Units, rect: Rect, work: Rect, scale: f64) -> Screen {
        let scale = if scale.is_finite() && scale > 0.0 { scale } else { 1.0 };
        let k = match units {
            Units::Logical => scale,
            Units::Physical => 1.0,
        };
        let to = |r: Rect| Rect { x: r.x / k, y: r.y / k, w: r.w / k, h: r.h / k };
        Screen { rect: to(rect), work: to(work), scale }
    }
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Place {
    /// The saved spot, as the logical position the window builder takes.
    At { x: f64, y: f64 },
    /// Centred on the main display.
    Center,
    /// Wherever the system puts a new window (Wayland: the compositor decides).
    System,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Plan {
    pub width: f64,
    pub height: f64,
    pub place: Place,
    pub maximized: bool,
    pub fullscreen: bool,
}

/// How to make the window from a saved frame (`None`: no frame, make the window the config describes).
/// `positions`: whether this system lets an app read and set its window's position (not on Wayland).
pub fn plan(
    saved: Option<&Saved>,
    screens: &[Screen],
    primary: Option<usize>,
    units: Units,
    min: (f64, f64),
    positions: bool,
    restore_fullscreen: bool,
) -> Option<Plan> {
    let s = saved.filter(|s| s.valid())?;
    let (w, h) = (s.width.max(min.0), s.height.max(min.1));
    let (maximized, fullscreen) = (s.maximized, s.fullscreen && restore_fullscreen);
    if let (true, Some(x), Some(y)) = (positions, s.x, s.y) {
        let k = units.per_logical(s.scale);
        let (cx, cy) = (x + w * k / 2.0, y + h * k / 2.0);
        if let Some(on) = screens.iter().find(|m| m.rect.contains(cx, cy)) {
            // The size stays as saved, even past this display's work area (a window across two displays).
            // A corner on no display (pushed past the left or top edge) moves onto the centre's display, so the
            // title bar can be reached; the centre then still lies on it.
            let (x, y) = if screens.iter().any(|m| m.rect.contains(x, y)) { (x, y) } else { (x.max(on.rect.x), y.max(on.rect.y)) };
            // Windows: the builder's logical position becomes physical at the scale of the display it lands on
            let at = screens.iter().find(|m| m.rect.contains(x, y)).unwrap_or(on);
            let k = units.per_logical(at.scale);
            return Some(Plan { width: w, height: h, place: Place::At { x: x / k, y: y / k }, maximized, fullscreen });
        }
    }
    // No usable spot: keep the size, fitted to the main display's work area, never below the minimum.
    let (w, h) = match primary.and_then(|i| screens.get(i)).or(screens.first()) {
        Some(m) => {
            let k = units.per_logical(m.scale);
            (w.min(m.work.w / k).max(min.0), h.min(m.work.h / k).max(min.1))
        }
        None => (w, h),
    };
    let place = if positions { Place::Center } else { Place::System };
    Some(Plan { width: w, height: h, place, maximized, fullscreen })
}

/// Whether this Linux session's windows are Wayland ones (GTK picks the first backend `GDK_BACKEND` names, else
/// Wayland when `WAYLAND_DISPLAY` is set).
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
pub fn wayland(display: Option<&str>, backend: Option<&str>) -> bool {
    match backend.and_then(|b| b.split(',').next()).map(str::trim).unwrap_or("") {
        "wayland" => true,
        "x11" => false,
        _ => display.is_some_and(|d| !d.is_empty()),
    }
}

/// Whether omher can read and set the window's position here.
pub fn positions_work() -> bool {
    #[cfg(target_os = "linux")]
    {
        !wayland(std::env::var("WAYLAND_DISPLAY").ok().as_deref(), std::env::var("GDK_BACKEND").ok().as_deref())
    }
    #[cfg(not(target_os = "linux"))]
    {
        true
    }
}

// ---------------------------------------------------------------------------------------------
// What is saved
// ---------------------------------------------------------------------------------------------

/// The window as it is now: the corner in desktop units, the size in logical pixels.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Seen {
    pub x: Option<f64>,
    pub y: Option<f64>,
    pub width: f64,
    pub height: f64,
    pub scale: f64,
    pub minimized: bool,
    pub maximized: bool,
    pub fullscreen: bool,
}

/// The frame to save after seeing the window, or `None` when nothing is to be written: minimised, unchanged, or
/// maximised / full screen before any ordinary frame is known.
pub fn merge(prev: Option<&Saved>, seen: &Seen) -> Option<Saved> {
    if seen.minimized {
        return None;
    }
    let next = if seen.maximized || seen.fullscreen {
        Saved { maximized: seen.maximized, fullscreen: seen.fullscreen, ..*prev? }
    } else {
        let r = |v: f64| (v * 100.0).round() / 100.0;
        Saved {
            v: 1,
            x: seen.x.map(r),
            y: seen.y.map(r),
            width: r(seen.width),
            height: r(seen.height),
            scale: seen.scale,
            maximized: false,
            fullscreen: false,
        }
    };
    (next.valid() && prev != Some(&next)).then_some(next)
}

/// A trailing debounce: each move or resize pushes the save to `SETTLE` after it.
#[derive(Debug, Default)]
pub struct Debounce {
    due: Option<Instant>,
}

#[derive(Debug, PartialEq)]
pub enum Wait {
    Idle,
    For(Duration),
    Due,
}

impl Debounce {
    pub fn bump(&mut self, now: Instant) {
        self.due = Some(now + SETTLE);
    }
    pub fn cancel(&mut self) {
        self.due = None;
    }
    pub fn wait(&self, now: Instant) -> Wait {
        match self.due {
            None => Wait::Idle,
            Some(d) if d <= now => Wait::Due,
            Some(d) => Wait::For(d - now),
        }
    }
}

// ---------------------------------------------------------------------------------------------
// The live window
// ---------------------------------------------------------------------------------------------

struct Inner {
    saved: Option<Saved>,
    debounce: Debounce,
}

pub struct WindowState {
    home: Option<PathBuf>,
    positions: bool,
    inner: Mutex<Inner>,
    wake: Condvar,
}

impl WindowState {
    fn bump(&self) {
        if let Ok(mut g) = self.inner.lock() {
            g.debounce.bump(Instant::now());
            self.wake.notify_one();
        }
    }

    fn cancel(&self) {
        if let Ok(mut g) = self.inner.lock() {
            g.debounce.cancel();
        }
    }

    /// Lay what was seen over the saved frame and write it when it changed.
    fn record(&self, seen: &Seen) {
        let Ok(mut g) = self.inner.lock() else { return };
        let Some(next) = merge(g.saved.as_ref(), seen) else { return };
        if let Some(home) = &self.home {
            if let Err(e) = write(home, &next) {
                eprintln!("omher: window frame not saved: {e}");
                return;
            }
        }
        g.saved = Some(next);
    }
}

fn seen<R: Runtime>(w: &tauri::WebviewWindow<R>, positions: bool) -> Option<Seen> {
    let scale = w.scale_factor().ok().filter(|s| s.is_finite() && *s > 0.0)?;
    let size = w.inner_size().ok()?;
    // the frame's corner, the one the window is made at (module comment)
    let pos = if positions { w.outer_position().ok() } else { None };
    let k = match Units::HERE {
        Units::Logical => scale,
        Units::Physical => 1.0,
    };
    Some(Seen {
        x: pos.map(|p| p.x as f64 / k),
        y: pos.map(|p| p.y as f64 / k),
        width: size.width as f64 / scale,
        height: size.height as f64 / scale,
        scale,
        minimized: w.is_minimized().unwrap_or(false),
        maximized: w.is_maximized().unwrap_or(false),
        fullscreen: w.is_fullscreen().unwrap_or(false),
    })
}

/// Make the main window from the config, at the saved frame when there is a usable one, and start saving it.
pub fn make_main<R: Runtime>(app: &AppHandle<R>, home: Option<PathBuf>) -> tauri::Result<()> {
    let conf = app.config().app.windows.iter().find(|w| w.label == "main").cloned().unwrap_or_default();
    let positions = positions_work();
    let saved = home.as_deref().and_then(read);
    let monitors = app.available_monitors().unwrap_or_default();
    let primary = app.primary_monitor().ok().flatten();
    let screens: Vec<Screen> = monitors
        .iter()
        .map(|m| {
            let (p, s, wa) = (m.position(), m.size(), m.work_area());
            Screen::from_physical(
                Units::HERE,
                Rect { x: p.x as f64, y: p.y as f64, w: s.width as f64, h: s.height as f64 },
                Rect {
                    x: wa.position.x as f64,
                    y: wa.position.y as f64,
                    w: wa.size.width as f64,
                    h: wa.size.height as f64,
                },
                m.scale_factor(),
            )
        })
        .collect();
    let primary = primary.and_then(|p| monitors.iter().position(|m| m.position() == p.position() && m.size() == p.size()));
    let min = (conf.min_width.unwrap_or(0.0), conf.min_height.unwrap_or(0.0));
    let mut b = WebviewWindowBuilder::from_config(app, &conf)?;
    let plan = plan(saved.as_ref(), &screens, primary, Units::HERE, min, positions, RESTORE_FULLSCREEN);
    if let Some(p) = plan {
        // macOS: the maximise waits until the window is made (below)
        b = b.inner_size(p.width, p.height).maximized(p.maximized && !cfg!(target_os = "macos")).fullscreen(p.fullscreen);
        b = match p.place {
            Place::At { x, y } => b.position(x, y),
            Place::Center => b.center(),
            Place::System => b,
        };
    }
    // A window the saved frame cannot make (whatever the system refused) is made as the config describes, so a bad
    // frame never leaves omher without its window; only a failure of that plain window too stops the start, as
    // before this module.
    let window = match b.build() {
        Ok(w) => w,
        Err(e) => {
            eprintln!("omher: the window could not be made at its saved frame ({e}); making the default window");
            WebviewWindowBuilder::from_config(app, &conf)?.build()?
        }
    };
    // macOS: a maximise asked of the builder is undone by Tauri moving the new frame to the builder's position
    // (measured: the zoom ran, then the window went back to the saved corner at the zoomed size, no longer zoomed).
    // Asked after, it zooms from the saved frame, which is then what un-maximising returns to.
    if cfg!(target_os = "macos") && plan.is_some_and(|p| p.maximized) {
        let _ = window.maximize();
    }
    let state = Arc::new(WindowState {
        home,
        positions,
        inner: Mutex::new(Inner { saved, debounce: Debounce::default() }),
        wake: Condvar::new(),
    });
    app.manage(Arc::clone(&state));
    let handle = app.clone();
    std::thread::spawn(move || loop {
        let Ok(mut g) = state.inner.lock() else { return };
        loop {
            g = match g.debounce.wait(Instant::now()) {
                Wait::Due => break,
                Wait::Idle => match state.wake.wait(g) {
                    Ok(g) => g,
                    Err(_) => return,
                },
                Wait::For(d) => match state.wake.wait_timeout(g, d) {
                    Ok((g, _)) => g,
                    Err(_) => return,
                },
            };
        }
        g.debounce.cancel();
        drop(g);
        // the window is read with the lock let go: Tauri answers its getters on the main thread
        flush(&handle);
    });
    // once the window has settled, its frame as made is saved (a centred fallback, for one)
    app.state::<Arc<WindowState>>().bump();
    Ok(())
}

/// Save the main window's frame now (the window closes or hides, omher quits), dropping a pending save.
pub fn flush<R: Runtime>(app: &AppHandle<R>) {
    let Some(state) = app.try_state::<Arc<WindowState>>() else { return };
    state.cancel();
    let Some(w) = app.get_webview_window("main") else { return };
    if let Some(seen) = seen(&w, state.positions) {
        state.record(&seen);
    }
}

/// Moves and resizes of the main window wait for `SETTLE`; its close saves at once, before tray.rs hides it.
pub fn window_event<R: Runtime>(window: &tauri::Window<R>, event: &WindowEvent) {
    if window.label() != "main" {
        return;
    }
    let Some(state) = window.app_handle().try_state::<Arc<WindowState>>() else { return };
    match event {
        WindowEvent::Moved(_) | WindowEvent::Resized(_) | WindowEvent::ScaleFactorChanged { .. } => state.bump(),
        WindowEvent::CloseRequested { .. } => flush(window.app_handle()),
        _ => {}
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const MIN: (f64, f64) = (900.0, 600.0);

    fn saved(x: f64, y: f64, w: f64, h: f64, scale: f64) -> Saved {
        Saved { v: 1, x: Some(x), y: Some(y), width: w, height: h, scale, maximized: false, fullscreen: false }
    }

    fn rect(x: f64, y: f64, w: f64, h: f64) -> Rect {
        Rect { x, y, w, h }
    }

    /// A display given as Tauri reports it (physical pixels), with a 25-pixel menu bar off its work area.
    fn screen(units: Units, x: f64, y: f64, w: f64, h: f64, scale: f64) -> Screen {
        Screen::from_physical(units, rect(x, y, w, h), rect(x, y + 25.0 * scale, w, h - 25.0 * scale), scale)
    }

    /// A 1512x982 point Retina built-in at the origin and a 2560x1440 external display to its right, as tao reports
    /// them on macOS: each display's point rectangle times its own scale (the external one starts at 1512 x 1).
    fn mac_desk() -> Vec<Screen> {
        vec![screen(Units::Logical, 0.0, 0.0, 3024.0, 1964.0, 2.0), screen(Units::Logical, 1512.0, 0.0, 2560.0, 1440.0, 1.0)]
    }

    fn plan_mac(s: &Saved, screens: &[Screen]) -> Option<Plan> {
        plan(Some(s), screens, Some(0), Units::Logical, MIN, true, true)
    }

    #[test]
    fn no_file_means_the_default_window() {
        assert_eq!(plan(None, &mac_desk(), Some(0), Units::Logical, MIN, true, true), None);
        let bad = Saved { width: -5.0, ..saved(0.0, 0.0, 1000.0, 700.0, 1.0) };
        assert_eq!(plan_mac(&bad, &mac_desk()), None, "an invalid frame is no frame");
    }

    #[test]
    fn a_centre_on_a_display_keeps_the_spot_and_the_size() {
        // macOS displays are laid out in points: the built-in's 3024 physical pixels are 1512 points
        let desk = mac_desk();
        assert_eq!(desk[0].rect, rect(0.0, 0.0, 1512.0, 982.0));
        assert_eq!(desk[1].rect, rect(1512.0, 0.0, 2560.0, 1440.0));
        let p = plan_mac(&saved(1600.0, 100.0, 1400.0, 900.0, 1.0), &desk).unwrap();
        assert_eq!(p.place, Place::At { x: 1600.0, y: 100.0 });
        assert_eq!((p.width, p.height), (1400.0, 900.0));
        // larger than the external display's work area, across both: still kept as saved
        let p = plan_mac(&saved(100.0, 0.0, 3840.0, 1000.0, 2.0), &desk).unwrap();
        assert_eq!((p.width, p.height, p.place), (3840.0, 1000.0, Place::At { x: 100.0, y: 0.0 }));
    }

    #[test]
    fn the_centre_decides_not_the_corner() {
        // the corner at x=1510 is two points short of the external display, the centre is well on it
        let p = plan_mac(&saved(1510.0, 50.0, 1200.0, 800.0, 1.0), &mac_desk()).unwrap();
        assert_eq!(p.place, Place::At { x: 1510.0, y: 50.0 });
        // a corner past the left edge of everything: the window moves onto the centre's display, size kept
        let p = plan_mac(&saved(-40.0, -10.0, 1000.0, 700.0, 2.0), &mac_desk()).unwrap();
        assert_eq!((p.place, p.width), (Place::At { x: 0.0, y: 0.0 }, 1000.0));
    }

    #[test]
    fn a_centre_off_every_display_is_centred_on_the_main_one_and_fitted_to_it() {
        let p = plan_mac(&saved(9000.0, 9000.0, 1400.0, 900.0, 1.0), &mac_desk()).unwrap();
        assert_eq!(p.place, Place::Center);
        // the built-in's work area is 1512 x 957 points
        assert_eq!((p.width, p.height), (1400.0, 900.0));
        let p = plan_mac(&saved(9000.0, 9000.0, 2400.0, 1300.0, 1.0), &mac_desk()).unwrap();
        assert_eq!((p.width, p.height), (1512.0, 957.0));
    }

    #[test]
    fn a_frame_left_on_a_display_that_is_gone_is_centred_on_the_main_one() {
        let on_external = saved(2000.0, 200.0, 2400.0, 1200.0, 1.0);
        assert!(matches!(plan_mac(&on_external, &mac_desk()).unwrap().place, Place::At { .. }));
        let only_builtin = vec![mac_desk()[0]];
        let p = plan_mac(&on_external, &only_builtin).unwrap();
        assert_eq!((p.place, p.width, p.height), (Place::Center, 1512.0, 957.0));
        // no display reported at all: the size is kept and the window centred
        let p = plan_mac(&on_external, &[]).unwrap();
        assert_eq!((p.place, p.width, p.height), (Place::Center, 2400.0, 1200.0));
    }

    #[test]
    fn windows_works_in_physical_pixels_and_keeps_the_logical_size_across_scales() {
        // a 3840x2160 display at 150 % and a 1920x1080 one at 100 % to its right, in physical pixels
        let desk = vec![
            screen(Units::Physical, 0.0, 0.0, 3840.0, 2160.0, 1.5),
            screen(Units::Physical, 3840.0, 0.0, 1920.0, 1080.0, 1.0),
        ];
        assert_eq!(desk[1].rect, rect(3840.0, 0.0, 1920.0, 1080.0));
        // saved on the 150 % display: the centre is 200 + 1000 * 1.5 / 2 = 950, the builder gets 200 / 1.5
        let p = plan(Some(&saved(200.0, 300.0, 1000.0, 700.0, 1.5)), &desk, Some(0), Units::Physical, MIN, true, true).unwrap();
        assert_eq!((p.width, p.height), (1000.0, 700.0));
        let Place::At { x, y } = p.place else { panic!("{p:?}") };
        assert!((x - 200.0 / 1.5).abs() < 1e-9 && (y - 200.0).abs() < 1e-9, "{x} {y}");
        // saved on the 100 % display at x=4000: its position goes as is, the logical size unchanged
        let p = plan(Some(&saved(4000.0, 100.0, 1000.0, 700.0, 1.0)), &desk, Some(0), Units::Physical, MIN, true, true).unwrap();
        assert_eq!((p.place, p.width), (Place::At { x: 4000.0, y: 100.0 }, 1000.0));
        // the display's scale changed since (150 % -> 100 %): the logical size stays, nothing shrinks or grows
        let rescaled = vec![screen(Units::Physical, 0.0, 0.0, 3840.0, 2160.0, 1.0)];
        let p = plan(Some(&saved(200.0, 300.0, 1000.0, 700.0, 1.5)), &rescaled, Some(0), Units::Physical, MIN, true, true).unwrap();
        assert_eq!((p.place, p.width, p.height), (Place::At { x: 200.0, y: 300.0 }, 1000.0, 700.0));
    }

    #[test]
    fn a_retina_move_keeps_the_logical_size() {
        // measured at scale 2 on the built-in, the window opens on the 1x external at the same logical size
        let p = plan_mac(&saved(1700.0, 100.0, 1300.0, 850.0, 2.0), &mac_desk()).unwrap();
        assert_eq!((p.width, p.height), (1300.0, 850.0));
    }

    #[test]
    fn the_minimum_size_holds() {
        let p = plan_mac(&saved(100.0, 100.0, 300.0, 200.0, 1.0), &mac_desk()).unwrap();
        assert_eq!((p.width, p.height), MIN);
        // a work area smaller than the minimum: the minimum wins
        let tiny = vec![screen(Units::Logical, 0.0, 0.0, 800.0, 500.0, 1.0)];
        let p = plan_mac(&saved(5000.0, 0.0, 1200.0, 800.0, 1.0), &tiny).unwrap();
        assert_eq!((p.place, p.width, p.height), (Place::Center, 900.0, 600.0));
    }

    #[test]
    fn flags_come_back_and_full_screen_only_where_it_is_restored() {
        let s = Saved { maximized: true, fullscreen: true, ..saved(100.0, 100.0, 1200.0, 800.0, 2.0) };
        let p = plan_mac(&s, &mac_desk()).unwrap();
        assert!(p.maximized && p.fullscreen);
        let p = plan(Some(&s), &mac_desk(), Some(0), Units::Logical, MIN, true, false).unwrap();
        assert!(p.maximized && !p.fullscreen);
    }

    #[test]
    fn wayland_keeps_the_size_and_lets_the_compositor_place_the_window() {
        let s = Saved { x: None, y: None, ..saved(0.0, 0.0, 2400.0, 800.0, 1.0) };
        let p = plan(Some(&s), &mac_desk(), Some(0), Units::Logical, MIN, false, true).unwrap();
        assert_eq!((p.place, p.width, p.height), (Place::System, 1512.0, 800.0));
        // a position saved under X11 is not used under Wayland
        let p = plan(Some(&saved(100.0, 100.0, 1200.0, 800.0, 1.0)), &mac_desk(), Some(0), Units::Logical, MIN, false, true);
        assert_eq!(p.unwrap().place, Place::System);
        assert!(wayland(Some("wayland-0"), None));
        assert!(wayland(Some("wayland-0"), Some("wayland,x11")));
        assert!(!wayland(Some("wayland-0"), Some("x11")));
        assert!(!wayland(None, None));
        assert!(!wayland(Some(""), Some("")));
        assert!(wayland(None, Some("wayland")));
    }

    #[test]
    fn the_file_parses_only_when_every_field_holds() {
        let good = r#"{"v":1,"x":10.5,"y":-20,"width":1280,"height":820,"scale":2,"maximized":false,"fullscreen":false}"#;
        assert_eq!(parse(good), Some(Saved { x: Some(10.5), y: Some(-20.0), ..saved(0.0, 0.0, 1280.0, 820.0, 2.0) }));
        let no_spot = r#"{"v":1,"width":1280,"height":820,"scale":1,"maximized":true,"fullscreen":false}"#;
        assert_eq!(parse(no_spot).map(|s| (s.x, s.maximized)), Some((None, true)));
        for bad in [
            "",
            "null",
            "[]",
            "{not json",
            r#"{"v":2,"x":0,"y":0,"width":1280,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":-1280,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":0,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1e9,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1e999,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":NaN,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":1e12,"y":0,"width":1280,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"width":1280,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1280,"height":820,"scale":0,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1280,"height":820,"scale":100,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":"0","y":0,"width":1280,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1280,"height":820,"scale":1,"maximized":"yes","fullscreen":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1280,"height":820,"scale":1,"maximized":false}"#,
            r#"{"v":1,"x":0,"y":0,"width":1280,"height":820,"scale":1,"maximized":false,"fullscreen":false,"url":"x"}"#,
            r#"{"v":-1,"x":0,"y":0,"width":1280,"height":820,"scale":1,"maximized":false,"fullscreen":false}"#,
        ] {
            assert_eq!(parse(bad), None, "{bad}");
        }
    }

    fn tmp_home(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("omher-window-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn the_file_round_trips_owner_only_and_a_large_or_odd_file_reads_as_none() {
        let home = tmp_home("rt");
        assert_eq!(read(&home), None, "missing file = default window");
        let s = saved(12.0, 34.0, 1300.0, 860.0, 2.0);
        write(&home, &s).unwrap();
        assert_eq!(read(&home), Some(s));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(path(&home)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        assert!(!home.join(".omher/window.json.tmp").exists());
        assert!(write(&home, &Saved { width: f64::NAN, ..s }).is_err(), "an invalid frame is never written");
        assert_eq!(read(&home), Some(s));
        // a 10 MB file is not read
        std::fs::write(path(&home), vec![b' '; 10 * 1024 * 1024]).unwrap();
        assert_eq!(read(&home), None);
        // a valid frame padded past the cap is not read either
        let padded = format!("{}{}", serde_json::to_string(&s).unwrap(), " ".repeat(MAX_FILE as usize));
        std::fs::write(path(&home), padded).unwrap();
        assert_eq!(read(&home), None);
        // a folder in its place
        std::fs::remove_file(path(&home)).unwrap();
        std::fs::create_dir(path(&home)).unwrap();
        assert_eq!(read(&home), None);
        let _ = std::fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    #[test]
    fn a_symlinked_file_is_not_read() {
        let home = tmp_home("link");
        let real = home.join("real.json");
        std::fs::write(&real, serde_json::to_string(&saved(1.0, 2.0, 1000.0, 700.0, 1.0)).unwrap()).unwrap();
        std::fs::create_dir_all(home.join(".omher")).unwrap();
        std::os::unix::fs::symlink(&real, path(&home)).unwrap();
        assert_eq!(read(&home), None);
        let _ = std::fs::remove_dir_all(&home);
    }

    fn seen(x: f64, y: f64, w: f64, h: f64) -> Seen {
        Seen { x: Some(x), y: Some(y), width: w, height: h, scale: 2.0, minimized: false, maximized: false, fullscreen: false }
    }

    #[test]
    fn what_is_saved_after_seeing_the_window() {
        let prev = saved(10.0, 20.0, 1200.0, 800.0, 2.0);
        // an ordinary frame replaces the saved one, rounded to hundredths
        assert_eq!(merge(Some(&prev), &seen(30.004, 40.0, 1300.0, 850.0)), Some(saved(30.0, 40.0, 1300.0, 850.0, 2.0)));
        // unchanged: nothing to write
        assert_eq!(merge(Some(&prev), &seen(10.0, 20.0, 1200.0, 800.0)), None);
        // minimised: nothing, whatever its frame
        assert_eq!(merge(Some(&prev), &Seen { minimized: true, ..seen(-32000.0, -32000.0, 160.0, 28.0) }), None);
        // maximised: the ordinary frame stays, the flag is saved
        let max = merge(Some(&prev), &Seen { maximized: true, ..seen(0.0, 0.0, 1512.0, 957.0) }).unwrap();
        assert_eq!(max, Saved { maximized: true, ..prev });
        let full = merge(Some(&max), &Seen { fullscreen: true, ..seen(0.0, 0.0, 1512.0, 982.0) }).unwrap();
        assert_eq!(full, Saved { fullscreen: true, ..prev });
        // maximised before any ordinary frame is known: nothing
        assert_eq!(merge(None, &Seen { maximized: true, ..seen(0.0, 0.0, 1512.0, 957.0) }), None);
        // back to an ordinary frame: both flags off
        assert_eq!(merge(Some(&full), &seen(10.0, 20.0, 1200.0, 800.0)), Some(prev));
        // no position here (Wayland)
        let w = merge(None, &Seen { x: None, y: None, ..seen(0.0, 0.0, 1000.0, 700.0) }).unwrap();
        assert_eq!((w.x, w.y, w.width), (None, None, 1000.0));
        // a degenerate frame (a zero-sized window) is never saved
        assert_eq!(merge(Some(&prev), &seen(10.0, 20.0, 0.0, 0.0)), None);
    }

    #[test]
    fn saving_waits_until_moves_settle() {
        let t0 = Instant::now();
        let mut d = Debounce::default();
        assert_eq!(d.wait(t0), Wait::Idle);
        d.bump(t0);
        assert_eq!(d.wait(t0), Wait::For(SETTLE));
        // a drag keeps pushing it back
        let t1 = t0 + Duration::from_millis(300);
        d.bump(t1);
        assert_eq!(d.wait(t0 + SETTLE), Wait::For(Duration::from_millis(300)));
        assert_eq!(d.wait(t1 + SETTLE), Wait::Due);
        assert_eq!(d.wait(t1 + SETTLE + Duration::from_secs(5)), Wait::Due);
        // a save done at once (close, quit) drops the pending one
        d.cancel();
        assert_eq!(d.wait(t1 + SETTLE), Wait::Idle);
    }
}
