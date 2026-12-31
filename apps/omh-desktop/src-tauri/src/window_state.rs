//! Persist and safely restore the main window geometry without extra crates.

use serde_json::{json, Value};
use std::{
    fs::{self, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::Mutex,
    time::{Duration, Instant},
};
use tauri::{
    App, AppHandle, Manager, PhysicalPosition, PhysicalSize, Position, Size, Window, WindowEvent,
};

const STATE_FILE: &str = "window-state.json";
const MAX_STATE_BYTES: u64 = 4096;
const MIN_WIDTH: u32 = 820;
const MAX_WIDTH: u32 = 7680;
const MIN_HEIGHT: u32 = 560;
const MAX_HEIGHT: u32 = 4320;
const SAVE_DEBOUNCE: Duration = Duration::from_millis(500);

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct WindowGeometry {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
    pub maximized: bool,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct MonitorRect {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
}

#[derive(Default)]
struct TrackerInner {
    current: Option<WindowGeometry>,
    dirty: bool,
    last_saved: Option<Instant>,
}

#[derive(Default)]
pub struct WindowState {
    inner: Mutex<TrackerInner>,
}

fn state_path(app: &AppHandle) -> Option<PathBuf> {
    app.path()
        .app_local_data_dir()
        .ok()
        .map(|dir| dir.join(STATE_FILE))
}

fn parse_geometry(raw: &str) -> Option<WindowGeometry> {
    let val: Value = serde_json::from_str(raw).ok()?;
    let obj = val.as_object()?;
    let x = i32::try_from(obj.get("x")?.as_i64()?).ok()?;
    let y = i32::try_from(obj.get("y")?.as_i64()?).ok()?;
    let width = u32::try_from(obj.get("width")?.as_u64()?).ok()?;
    let height = u32::try_from(obj.get("height")?.as_u64()?).ok()?;
    let maximized = obj.get("maximized").and_then(Value::as_bool).unwrap_or(false);
    if !(MIN_WIDTH..=MAX_WIDTH).contains(&width) || !(MIN_HEIGHT..=MAX_HEIGHT).contains(&height) {
        return None;
    }
    Some(WindowGeometry {
        x,
        y,
        width,
        height,
        maximized,
    })
}

fn read_geometry(path: &Path) -> Option<WindowGeometry> {
    let meta = fs::symlink_metadata(path).ok()?;
    if !meta.file_type().is_file() || meta.len() > MAX_STATE_BYTES {
        return None;
    }
    let mut raw = String::new();
    fs::File::open(path)
        .ok()?
        .take(MAX_STATE_BYTES)
        .read_to_string(&mut raw)
        .ok()?;
    parse_geometry(&raw)
}

fn write_geometry(path: &Path, geom: WindowGeometry) -> std::io::Result<()> {
    let parent = path
        .parent()
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "missing parent"))?;
    fs::create_dir_all(parent)?;
    if fs::symlink_metadata(parent).is_ok_and(|m| m.file_type().is_symlink()) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "symlink parent",
        ));
    }
    if fs::symlink_metadata(path).is_ok_and(|m| m.file_type().is_symlink()) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::PermissionDenied,
            "symlink state file",
        ));
    }
    let payload = serde_json::to_vec(&json!({
        "x": geom.x,
        "y": geom.y,
        "width": geom.width,
        "height": geom.height,
        "maximized": geom.maximized,
    }))
    .map_err(std::io::Error::other)?;
    let tmp = parent.join(format!(".{STATE_FILE}.{}.tmp", std::process::id()));
    let _ = fs::remove_file(&tmp);
    let mut opts = OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    {
        let mut file = opts.open(&tmp)?;
        file.write_all(&payload)?;
        file.sync_all()?;
    }
    #[cfg(windows)]
    {
        if path.exists() {
            let _ = fs::remove_file(path);
        }
    }
    if let Err(err) = fs::rename(&tmp, path) {
        let _ = fs::remove_file(&tmp);
        return Err(err);
    }
    Ok(())
}

/// Ensure at least a 120x32px grab area of the window's titlebar band sits on a visible monitor.
fn position_visible(geom: WindowGeometry, monitors: &[MonitorRect]) -> bool {
    let win_left = i64::from(geom.x);
    let win_top = i64::from(geom.y);
    let win_right = win_left + i64::from(geom.width);
    let bar_bottom = win_top + i64::from(geom.height.min(80));
    monitors.iter().any(|m| {
        let mon_left = i64::from(m.x);
        let mon_top = i64::from(m.y);
        let mon_right = mon_left + i64::from(m.width);
        let mon_bottom = mon_top + i64::from(m.height);
        let overlap_w = (win_right.min(mon_right) - win_left.max(mon_left)).max(0);
        let overlap_h = (bar_bottom.min(mon_bottom) - win_top.max(mon_top)).max(0);
        overlap_w >= 120 && overlap_h >= 32
    })
}

pub fn restore(app: &App) {
    let Some(path) = state_path(app.handle()) else {
        return;
    };
    let Some(geom) = read_geometry(&path) else {
        return;
    };
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    let monitors: Vec<MonitorRect> = window
        .available_monitors()
        .unwrap_or_default()
        .into_iter()
        .map(|m| MonitorRect {
            x: m.position().x,
            y: m.position().y,
            width: m.size().width,
            height: m.size().height,
        })
        .collect();
    let max_size = monitors
        .iter()
        .map(|m| (m.width, m.height))
        .reduce(|(mw, mh), (w, h)| (mw.max(w), mh.max(h)))
        .unwrap_or((MAX_WIDTH, MAX_HEIGHT));
    let width = geom.width.min(max_size.0).max(MIN_WIDTH);
    let height = geom.height.min(max_size.1).max(MIN_HEIGHT);
    let _ = window.set_size(Size::Physical(PhysicalSize::new(width, height)));
    if position_visible(geom, &monitors) {
        let _ = window.set_position(Position::Physical(PhysicalPosition::new(geom.x, geom.y)));
    }
    if geom.maximized {
        let _ = window.maximize();
    }
    let state = app.state::<WindowState>();
    let mut inner = state.inner.lock().unwrap_or_else(|e| e.into_inner());
    inner.current = Some(WindowGeometry {
        width,
        height,
        ..geom
    });
    inner.dirty = false;
}

pub fn on_window_event(window: &Window, event: &WindowEvent) {
    match event {
        WindowEvent::Resized(_) | WindowEvent::Moved(_) => {
            if window.is_minimized().unwrap_or(false) {
                return;
            }
            let maximized = window.is_maximized().unwrap_or(false);
            let state = window.app_handle().state::<WindowState>();
            let to_save = {
                let mut inner = state.inner.lock().unwrap_or_else(|e| e.into_inner());
                let next = if maximized {
                    inner.current.map(|prev| WindowGeometry {
                        maximized: true,
                        ..prev
                    })
                } else {
                    match (window.outer_position(), window.inner_size()) {
                        (Ok(pos), Ok(size))
                            if (MIN_WIDTH..=MAX_WIDTH).contains(&size.width)
                                && (MIN_HEIGHT..=MAX_HEIGHT).contains(&size.height) =>
                        {
                            Some(WindowGeometry {
                                x: pos.x,
                                y: pos.y,
                                width: size.width,
                                height: size.height,
                                maximized: false,
                            })
                        }
                        _ => None,
                    }
                };
                if let Some(geom) = next {
                    if inner.current != Some(geom) {
                        inner.current = Some(geom);
                        inner.dirty = true;
                    }
                }
                let due = inner.dirty
                    && inner
                        .last_saved
                        .is_none_or(|at| at.elapsed() >= SAVE_DEBOUNCE);
                if due {
                    inner.dirty = false;
                    inner.last_saved = Some(Instant::now());
                    inner.current
                } else {
                    None
                }
            };
            if let Some(geom) = to_save {
                if let Some(path) = state_path(window.app_handle()) {
                    let _ = write_geometry(&path, geom);
                }
            }
        }
        WindowEvent::CloseRequested { .. } => {
            flush(window.app_handle());
        }
        _ => {}
    }
}

pub fn flush(app: &AppHandle) {
    let state = app.state::<WindowState>();
    let to_save = {
        let mut inner = state.inner.lock().unwrap_or_else(|e| e.into_inner());
        if inner.dirty {
            inner.dirty = false;
            inner.last_saved = Some(Instant::now());
            inner.current
        } else {
            None
        }
    };
    if let Some(geom) = to_save {
        if let Some(path) = state_path(app) {
            let _ = write_geometry(&path, geom);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_geometry_validates_bounds_and_roundtrips() {
        let valid = WindowGeometry {
            x: 120,
            y: 80,
            width: 1440,
            height: 900,
            maximized: true,
        };
        let dir = std::env::temp_dir().join(format!(
            "omh-desktop-window-state-test-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        let path = dir.join(STATE_FILE);
        write_geometry(&path, valid).unwrap();
        assert_eq!(read_geometry(&path), Some(valid));
        let _ = fs::remove_dir_all(&dir);

        assert_eq!(
            parse_geometry(r#"{"x":0,"y":0,"width":200,"height":900}"#),
            None
        );
        assert_eq!(
            parse_geometry(r#"{"x":0,"y":0,"width":1440,"height":99999}"#),
            None
        );
        assert_eq!(parse_geometry("not json"), None);
    }

    #[test]
    fn position_visible_rejects_unplugged_offscreen_monitors() {
        let primary = MonitorRect {
            x: 0,
            y: 0,
            width: 1920,
            height: 1080,
        };
        let on_screen = WindowGeometry {
            x: 100,
            y: 50,
            width: 1200,
            height: 800,
            maximized: false,
        };
        let unplugged = WindowGeometry {
            x: 2400,
            y: 100,
            width: 1200,
            height: 800,
            maximized: false,
        };
        let bare_edge = WindowGeometry {
            x: 1890,
            y: 100,
            width: 1200,
            height: 800,
            maximized: false,
        };
        assert!(position_visible(on_screen, &[primary]));
        assert!(!position_visible(unplugged, &[primary]));
        assert!(!position_visible(bare_edge, &[primary]));
        assert!(!position_visible(on_screen, &[]));
    }

    #[cfg(unix)]
    #[test]
    fn refuses_symlink_state_file() {
        use std::os::unix::fs::symlink;
        let dir = std::env::temp_dir().join(format!(
            "omh-desktop-window-symlink-test-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let target = dir.join("target.json");
        fs::write(&target, r#"{"x":10,"y":10,"width":1000,"height":700}"#).unwrap();
        let link = dir.join(STATE_FILE);
        symlink(&target, &link).unwrap();
        assert_eq!(read_geometry(&link), None);
        assert!(write_geometry(
            &link,
            WindowGeometry {
                x: 10,
                y: 10,
                width: 1000,
                height: 700,
                maximized: false,
            }
        )
        .is_err());
        let _ = fs::remove_dir_all(&dir);
    }
}
