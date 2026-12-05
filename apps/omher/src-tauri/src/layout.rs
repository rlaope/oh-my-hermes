//! Shape by Asking: live workspace layout customization via `~/.omher/layout.json`.
//!
//! Users or their coding agents (Hermes, Claude Code, Codex) can reshape omher's layout,
//! Kanban view, top Live Ops bar, sidebar density, quick links, and accent color by editing
//! `~/.omher/layout.json`. omher validates the file (64 KiB max, owner-only, rejecting symlinks
//! outside the user's home folder), falls back safely to defaults on any error, and hot-reloads
//! the UI via the `omher-layout-changed` event with zero restart.

use std::collections::HashSet;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, State};

/// Event emitted to the frontend whenever `~/.omher/layout.json` changes.
pub const EVENT: &str = "omher-layout-changed";

/// Maximum accepted size of `~/.omher/layout.json` (64 KiB).
pub const MAX_FILE: u64 = 64 * 1024;

/// Clamped bounds for `sidebar.width` (px).
pub const SIDEBAR_MIN: u32 = 180;
pub const SIDEBAR_MAX: u32 = 480;

/// Caps on quick links and text fields.
pub const MAX_QUICK_LINKS: usize = 12;
pub const MAX_LABEL_LEN: usize = 48;
pub const MAX_TITLE_LEN: usize = 80;

/// Polling interval for external edits to `~/.omher/layout.json`.
const POLL_EVERY: Duration = Duration::from_secs(1);

/// Monotonic suffix for atomic temp file names.
static TMP_SEQ: AtomicU64 = AtomicU64::new(0);

/// Concise agent manual printed by `omher --layout-skill` and written to `~/.omher/LAYOUT_AGENTS.md`.
pub const LAYOUT_GUIDE: &str = "\
# omher Shape by Asking — Layout Guide (`~/.omher/layout.json`)

You can customize omher Desktop's workspace live (no restart required) by editing `~/.omher/layout.json`.
omher watches this file (~1s), validates it safely, and hot-reloads the UI immediately.
If the JSON is invalid, omher falls back to the default layout and shows a 1-click Reset banner.

## Schema (version 1)

```json
{
  \"version\": 1,
  \"view\": \"default\",
  \"topBar\": {
    \"enabled\": false,
    \"showWorkingCount\": true,
    \"showCpu\": true,
    \"showDisk\": true,
    \"title\": \"Ops\",
    \"quickLinks\": [
      { \"label\": \"GitHub\", \"url\": \"https://github.com\" },
      { \"label\": \"Settings\", \"url\": \"omher://settings\" }
    ]
  },
  \"sidebar\": {
    \"hidden\": false,
    \"compact\": false,
    \"width\": 248
  },
  \"kanban\": {
    \"columns\": [\"working\", \"needs_you\", \"done\"]
  },
  \"accent\": \"#f07cc4\"
}
```

## Field Rules
- `version`: must be `1`.
- `view`: `\"default\"` | `\"kanban\"` | `\"focus-terminals\"` (default `\"default\"`).
- `topBar.enabled`: boolean — shows the live Ops top bar (working/needs-you counts, CPU/Disk chips, quick links, Reset).
- `topBar.showWorkingCount`, `topBar.showCpu`, `topBar.showDisk`: booleans (default `true`).
- `topBar.title`: optional short label (max 80 chars).
- `topBar.quickLinks`: up to 12 items `{ \"label\", \"url\" }`. URLs must use `http://`, `https://`, or `omher://` only.
- `sidebar.hidden`: boolean (default `false`).
- `sidebar.compact`: boolean (default `false`).
- `sidebar.width`: optional integer px, automatically clamped to `180..480`.
- `kanban.columns`: ordered non-empty subset of `[\"working\", \"needs_you\", \"done\"]`.
- `accent`: optional 6-digit hex color matching `^#[0-9a-fA-F]{6}$`.

## Safe Examples

### 1. Live Kanban + Ops Top Bar
```json
{
  \"version\": 1,
  \"view\": \"kanban\",
  \"topBar\": { \"enabled\": true, \"showWorkingCount\": true, \"showCpu\": true, \"showDisk\": true, \"quickLinks\": [] },
  \"sidebar\": { \"hidden\": false, \"compact\": true },
  \"kanban\": { \"columns\": [\"working\", \"needs_you\", \"done\"] }
}
```

### 2. Focus Terminals (Compact Sidebar + Accent)
```json
{
  \"version\": 1,
  \"view\": \"focus-terminals\",
  \"topBar\": { \"enabled\": true, \"title\": \"Focus\", \"quickLinks\": [] },
  \"sidebar\": { \"hidden\": false, \"compact\": true, \"width\": 210 },
  \"accent\": \"#5ea2f5\"
}
```

## Reset
Delete `~/.omher/layout.json` or click **Reset** in the Ops top bar or Settings -> General -> Appearance.
";

fn default_version() -> u32 {
    1
}

fn default_true() -> bool {
    true
}

fn default_kanban_columns() -> Vec<KanbanColumn> {
    vec![KanbanColumn::Working, KanbanColumn::NeedsYou, KanbanColumn::Done]
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum LayoutView {
    #[default]
    Default,
    Kanban,
    FocusTerminals,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum KanbanColumn {
    Working,
    NeedsYou,
    Done,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct QuickLink {
    pub label: String,
    pub url: String,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct TopBarConfig {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default = "default_true")]
    pub show_working_count: bool,
    #[serde(default = "default_true")]
    pub show_cpu: bool,
    #[serde(default = "default_true")]
    pub show_disk: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
    #[serde(default)]
    pub quick_links: Vec<QuickLink>,
}

impl Default for TopBarConfig {
    fn default() -> Self {
        Self {
            enabled: false,
            show_working_count: true,
            show_cpu: true,
            show_disk: true,
            title: None,
            quick_links: Vec::new(),
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct SidebarConfig {
    #[serde(default)]
    pub hidden: bool,
    #[serde(default)]
    pub compact: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub width: Option<u32>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct KanbanConfig {
    #[serde(default = "default_kanban_columns")]
    pub columns: Vec<KanbanColumn>,
}

impl Default for KanbanConfig {
    fn default() -> Self {
        Self { columns: default_kanban_columns() }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LayoutConfig {
    #[serde(default = "default_version")]
    pub version: u32,
    #[serde(default)]
    pub view: LayoutView,
    #[serde(default)]
    pub top_bar: TopBarConfig,
    #[serde(default)]
    pub sidebar: SidebarConfig,
    #[serde(default)]
    pub kanban: KanbanConfig,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accent: Option<String>,
}

impl Default for LayoutConfig {
    fn default() -> Self {
        Self {
            version: 1,
            view: LayoutView::Default,
            top_bar: TopBarConfig::default(),
            sidebar: SidebarConfig::default(),
            kanban: KanbanConfig::default(),
            accent: None,
        }
    }
}

/// Snapshot returned by `layout_read`, `layout_write`, `layout_reset`, and `omher-layout-changed`.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LayoutState {
    pub config: LayoutConfig,
    pub custom: bool,
    pub path: String,
    pub error: Option<String>,
}

/// Sanitize a single-line text label, collapsing control characters and capping Unicode char count.
fn clean_line(raw: &str, max_chars: usize) -> String {
    let mut out = String::new();
    let mut prev_space = true;
    for ch in raw.chars() {
        let c = if ch.is_control() { ' ' } else { ch };
        if c.is_whitespace() {
            if !prev_space {
                out.push(' ');
                prev_space = true;
            }
        } else {
            out.push(c);
            prev_space = false;
        }
    }
    let trimmed = out.trim();
    trimmed.chars().take(max_chars).collect()
}

/// Validate an accent hex color (`^#[0-9a-fA-F]{6}$`).
pub fn valid_accent(s: &str) -> bool {
    let bytes = s.as_bytes();
    bytes.len() == 7 && bytes[0] == b'#' && bytes[1..].iter().all(|b| b.is_ascii_hexdigit())
}

/// Validate a quick link URL: `http://`, `https://`, or `omher://` only, no whitespace/control chars or embedded creds.
pub fn valid_quick_link_url(url: &str) -> bool {
    if url.is_empty() || url.len() > 2048 || url.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return false;
    }
    if let Some(rest) = url.strip_prefix("https://").or_else(|| url.strip_prefix("http://")) {
        let host = rest.split(['/', '?', '#']).next().unwrap_or("");
        return !host.is_empty() && !host.contains('@') && !host.contains('\\');
    }
    if let Some(rest) = url.strip_prefix("omher://") {
        let head = rest.split(['/', '?', '#']).next().unwrap_or("");
        return !head.is_empty() && !rest.contains('\\') && !rest.contains("..");
    }
    false
}

impl LayoutConfig {
    /// Validate every field and apply safe clamping / normalization.
    pub fn validate_and_normalize(mut self) -> Result<Self, String> {
        if self.version != 1 {
            return Err(format!("unsupported layout version {} (expected 1)", self.version));
        }

        // Accent: optional ^#[0-9a-fA-F]{6}$
        self.accent = match self.accent {
            None => None,
            Some(raw) => {
                let trimmed = raw.trim();
                if trimmed.is_empty() {
                    None
                } else if valid_accent(trimmed) {
                    Some(trimmed.to_string())
                } else {
                    return Err(format!("invalid accent color '{trimmed}' (expected #RRGGBB)"));
                }
            }
        };

        // Sidebar width clamp: 180..=480
        self.sidebar.width = self.sidebar.width.map(|w| w.clamp(SIDEBAR_MIN, SIDEBAR_MAX));

        // TopBar title
        self.top_bar.title = self.top_bar.title.and_then(|s| {
            let cleaned = clean_line(&s, MAX_TITLE_LEN);
            (!cleaned.is_empty()).then_some(cleaned)
        });

        // TopBar quickLinks
        if self.top_bar.quick_links.len() > MAX_QUICK_LINKS {
            return Err(format!("too many quickLinks (max {MAX_QUICK_LINKS})"));
        }
        let mut links = Vec::with_capacity(self.top_bar.quick_links.len());
        for link in self.top_bar.quick_links {
            let label = clean_line(&link.label, MAX_LABEL_LEN);
            if label.is_empty() {
                return Err("quickLink label must not be empty".into());
            }
            let url = link.url.trim().to_string();
            if !valid_quick_link_url(&url) {
                return Err(format!("invalid quickLink url '{url}' (allowed: http://, https://, omher://)"));
            }
            links.push(QuickLink { label, url });
        }
        self.top_bar.quick_links = links;

        // Kanban columns: deduplicate preserving order, fallback to all 3 if empty
        let mut seen = HashSet::new();
        let mut cols = Vec::with_capacity(3);
        for c in self.kanban.columns {
            if seen.insert(c) {
                cols.push(c);
            }
        }
        if cols.is_empty() {
            cols = default_kanban_columns();
        }
        self.kanban.columns = cols;

        Ok(self)
    }
}

pub fn config_dir(home: &Path) -> PathBuf {
    home.join(".omher")
}

pub fn layout_path(home: &Path) -> PathBuf {
    config_dir(home).join("layout.json")
}

pub fn guide_path(home: &Path) -> PathBuf {
    config_dir(home).join("LAYOUT_AGENTS.md")
}

/// Reject symlinks whose target resolves outside the owner's `home` folder (or broken symlinks).
fn ensure_safe_path(home: &Path, path: &Path) -> Result<(), String> {
    let canon_home = fs::canonicalize(home).map_err(|e| format!("cannot resolve home: {e}"))?;
    let dir = config_dir(home);
    if let Ok(dir_meta) = fs::symlink_metadata(&dir) {
        if dir_meta.file_type().is_symlink() {
            let canon_dir = fs::canonicalize(&dir).map_err(|_| "config directory symlink is invalid".to_string())?;
            if !canon_dir.starts_with(&canon_home) {
                return Err("config directory symlink points outside home".into());
            }
        }
    }
    if let Ok(meta) = fs::symlink_metadata(path) {
        if meta.file_type().is_symlink() {
            let canon_target = fs::canonicalize(path).map_err(|_| "layout symlink is broken".to_string())?;
            if !canon_target.starts_with(&canon_home) {
                return Err("layout symlink points outside home".into());
            }
        }
        let target_meta = fs::metadata(path).map_err(|e| format!("cannot stat layout file: {e}"))?;
        if !target_meta.is_file() {
            return Err("layout path is not a regular file".into());
        }
    }
    Ok(())
}

/// Parse and validate a JSON string into a normalized [`LayoutConfig`].
pub fn parse_config(text: &str) -> Result<LayoutConfig, String> {
    let raw: LayoutConfig = serde_json::from_str(text).map_err(|e| format!("invalid JSON: {e}"))?;
    raw.validate_and_normalize()
}

/// Read and validate `~/.omher/layout.json`, falling back safely to defaults on any error.
pub fn read_state(home: &Path) -> LayoutState {
    let path = layout_path(home);
    let path_str = path.to_string_lossy().into_owned();

    // Missing file: clean default state.
    let meta = match fs::symlink_metadata(&path) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return LayoutState {
                config: LayoutConfig::default(),
                custom: false,
                path: path_str,
                error: None,
            };
        }
        Err(e) => {
            return LayoutState {
                config: LayoutConfig::default(),
                custom: false,
                path: path_str,
                error: Some(format!("could not read layout metadata: {e}")),
            };
        }
    };

    if let Err(err) = ensure_safe_path(home, &path) {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(err),
        };
    }

    // Check size on resolved metadata (handles valid in-home symlinks and plain files).
    let file_len = fs::metadata(&path).map(|m| m.len()).unwrap_or(meta.len());
    if file_len > MAX_FILE {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(format!("layout file exceeds {MAX_FILE} bytes")),
        };
    }

    let mut buf = Vec::new();
    let read_res = fs::File::open(&path).and_then(|f| f.take(MAX_FILE + 1).read_to_end(&mut buf));
    if let Err(e) = read_res {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(format!("could not read layout file: {e}")),
        };
    }
    if buf.len() as u64 > MAX_FILE {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(format!("layout file exceeds {MAX_FILE} bytes")),
        };
    }

    let text = match String::from_utf8(buf) {
        Ok(s) => s,
        Err(_) => {
            return LayoutState {
                config: LayoutConfig::default(),
                custom: true,
                path: path_str,
                error: Some("layout file is not valid UTF-8".into()),
            };
        }
    };

    match parse_config(&text) {
        Ok(config) => LayoutState {
            config,
            custom: true,
            path: path_str,
            error: None,
        },
        Err(err) => LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(err),
        },
    }
}

/// Write `body` atomically to `target` (temp file + rename, mode `0o600` on Unix).
fn atomic_write_owner_only(home: &Path, target: &Path, body: &[u8]) -> Result<(), String> {
    let dir = config_dir(home);
    ensure_safe_path(home, target)?;
    if !dir.exists() {
        fs::create_dir_all(&dir).map_err(|e| format!("could not create {}: {e}", dir.display()))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&dir, fs::Permissions::from_mode(0o700));
        }
    }
    let name = target.file_name().and_then(|n| n.to_str()).unwrap_or("layout.json");
    let seq = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
    let tmp = dir.join(format!(".{name}.tmp.{}.{seq}", std::process::id()));
    let _ = fs::remove_file(&tmp);
    let mut open = fs::OpenOptions::new();
    // create_new prevents following a pre-existing symlink at the temp path.
    open.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600);
    }
    let written = open.open(&tmp).and_then(|mut f| f.write_all(body).and_then(|_| f.sync_all()));
    if let Err(e) = written {
        let _ = fs::remove_file(&tmp);
        return Err(format!("could not write {}: {e}", tmp.display()));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600));
    }
    fs::rename(&tmp, target).map_err(|e| {
        let _ = fs::remove_file(&tmp);
        format!("could not save {}: {e}", target.display())
    })
}

/// Validate, normalize, and atomically write `~/.omher/layout.json` (mode `0600`).
pub fn write_config(home: &Path, config: LayoutConfig) -> Result<LayoutState, String> {
    let normalized = config.validate_and_normalize()?;
    let path = layout_path(home);
    let body = serde_json::to_string_pretty(&normalized).map_err(|e| e.to_string())? + "\n";
    if body.len() as u64 > MAX_FILE {
        return Err(format!("layout config exceeds {MAX_FILE} bytes"));
    }
    atomic_write_owner_only(home, &path, body.as_bytes())?;
    Ok(LayoutState {
        config: normalized,
        custom: true,
        path: path.to_string_lossy().into_owned(),
        error: None,
    })
}

/// Remove `~/.omher/layout.json` and return the clean default [`LayoutState`].
pub fn reset_config(home: &Path) -> Result<LayoutState, String> {
    let path = layout_path(home);
    let canon_home = fs::canonicalize(home).map_err(|e| format!("cannot resolve home: {e}"))?;
    let dir = config_dir(home);
    if let Ok(dir_meta) = fs::symlink_metadata(&dir) {
        if dir_meta.file_type().is_symlink() {
            let canon_dir = fs::canonicalize(&dir).map_err(|_| "config directory symlink is invalid".to_string())?;
            if !canon_dir.starts_with(&canon_home) {
                return Err("config directory symlink points outside home".into());
            }
        }
    }
    match fs::remove_file(&path) {
        Ok(()) => {}
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
        Err(e) => return Err(format!("could not remove {}: {e}", path.display())),
    }
    Ok(LayoutState {
        config: LayoutConfig::default(),
        custom: false,
        path: path.to_string_lossy().into_owned(),
        error: None,
    })
}

/// Atomically write the agent schema guide to `~/.omher/LAYOUT_AGENTS.md` (mode `0600`).
pub fn write_guide(home: &Path) -> Result<String, String> {
    let path = guide_path(home);
    atomic_write_owner_only(home, &path, LAYOUT_GUIDE.as_bytes())?;
    Ok(path.to_string_lossy().into_owned())
}

// ---------------------------------------------------------------------------------------------
// Lightweight file mtime + len poller (zero external crates)
// ---------------------------------------------------------------------------------------------

type FileStamp = Option<(Option<SystemTime>, u64)>;

fn file_stamp(path: &Path) -> FileStamp {
    // Check symlink_metadata first, then resolved metadata so symlink target changes are noticed too.
    let meta = fs::metadata(path).or_else(|_| fs::symlink_metadata(path)).ok()?;
    Some((meta.modified().ok(), meta.len()))
}

struct WatchState {
    stamp: FileStamp,
    last: LayoutState,
}

/// Managed app state for the lightweight `~/.omher/layout.json` poller.
pub struct LayoutWatcher {
    stop: Arc<AtomicBool>,
    state: Arc<Mutex<WatchState>>,
}

impl LayoutWatcher {
    /// Start polling `~/.omher/layout.json` every 1s for external edits.
    pub fn start(app: AppHandle, home: Option<PathBuf>) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let initial = match &home {
            Some(h) => WatchState {
                stamp: file_stamp(&layout_path(h)),
                last: read_state(h),
            },
            None => WatchState {
                stamp: None,
                last: LayoutState {
                    config: LayoutConfig::default(),
                    custom: false,
                    path: String::new(),
                    error: None,
                },
            },
        };
        let state = Arc::new(Mutex::new(initial));
        if let Some(home) = home {
            let stop_flag = Arc::clone(&stop);
            let shared = Arc::clone(&state);
            let _ = std::thread::Builder::new().name("omher-layout".into()).spawn(move || {
                let path = layout_path(&home);
                while !stop_flag.load(Ordering::Relaxed) {
                    std::thread::sleep(POLL_EVERY);
                    if stop_flag.load(Ordering::Relaxed) {
                        break;
                    }
                    let next_stamp = file_stamp(&path);
                    let changed = {
                        let guard = shared.lock().unwrap();
                        guard.stamp != next_stamp
                    };
                    if !changed {
                        continue;
                    }
                    let next_state = read_state(&home);
                    let should_emit = {
                        let mut guard = shared.lock().unwrap();
                        guard.stamp = next_stamp;
                        let diff = guard.last != next_state;
                        guard.last = next_state.clone();
                        diff
                    };
                    if should_emit {
                        let _ = app.emit(EVENT, next_state);
                    }
                }
            });
        }
        Self { stop, state }
    }

    /// Record a write/reset initiated by the app so the poller does not re-emit the same snapshot.
    pub fn sync_written(&self, home: &Path, next: &LayoutState) {
        let stamp = file_stamp(&layout_path(home));
        let mut guard = self.state.lock().unwrap();
        guard.stamp = stamp;
        guard.last = next.clone();
    }

    /// Stop the polling thread on app quit.
    pub fn quit(&self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

// ---------------------------------------------------------------------------------------------
// Tauri commands
// ---------------------------------------------------------------------------------------------

#[tauri::command]
pub async fn layout_read() -> Result<LayoutState, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let home = crate::user_home()?;
        Ok(read_state(&home))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn layout_write(app: AppHandle, watcher: State<'_, LayoutWatcher>, config: LayoutConfig) -> Result<LayoutState, String> {
    let home = crate::user_home()?;
    let home_for_write = home.clone();
    let state = tauri::async_runtime::spawn_blocking(move || write_config(&home_for_write, config))
        .await
        .map_err(|e| e.to_string())??;
    watcher.sync_written(&home, &state);
    let _ = app.emit(EVENT, state.clone());
    Ok(state)
}

#[tauri::command]
pub async fn layout_reset(app: AppHandle, watcher: State<'_, LayoutWatcher>) -> Result<LayoutState, String> {
    let home = crate::user_home()?;
    let home_for_reset = home.clone();
    let state = tauri::async_runtime::spawn_blocking(move || reset_config(&home_for_reset))
        .await
        .map_err(|e| e.to_string())??;
    watcher.sync_written(&home, &state);
    let _ = app.emit(EVENT, state.clone());
    Ok(state)
}

#[tauri::command]
pub async fn layout_write_guide() -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(|| {
        let home = crate::user_home()?;
        write_guide(&home)
    })
    .await
    .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_home(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("omher-layout-{tag}-{}-{}", std::process::id(), TMP_SEQ.fetch_add(1, Ordering::Relaxed)));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn default_when_file_missing_and_default_json_parse() {
        let home = temp_home("default");
        let st = read_state(&home);
        assert_eq!(st.config, LayoutConfig::default());
        assert!(!st.custom);
        assert!(st.error.is_none());

        let parsed = parse_config("{}").unwrap();
        assert_eq!(parsed.version, 1);
        assert_eq!(parsed.view, LayoutView::Default);
        assert!(!parsed.top_bar.enabled);
        assert!(parsed.top_bar.show_working_count);
        assert!(parsed.top_bar.show_cpu);
        assert!(parsed.top_bar.show_disk);
        assert_eq!(parsed.kanban.columns, vec![KanbanColumn::Working, KanbanColumn::NeedsYou, KanbanColumn::Done]);
        assert!(parsed.accent.is_none());
        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn valid_kanban_and_topbar_parses_cleanly() {
        let raw = r##"{
            "version": 1,
            "view": "kanban",
            "topBar": {
                "enabled": true,
                "showWorkingCount": true,
                "showCpu": false,
                "showDisk": true,
                "title": "  Ops Deck \n",
                "quickLinks": [
                    { "label": "GitHub", "url": "https://github.com/rlaope/oh-my-hermes" },
                    { "label": "Local", "url": "http://localhost:3000" },
                    { "label": "Settings", "url": "omher://settings" }
                ]
            },
            "sidebar": { "hidden": false, "compact": true, "width": 260 },
            "kanban": { "columns": ["needs_you", "working", "needs_you"] },
            "accent": "#3a7fe0"
        }"##;
        let cfg = parse_config(raw).unwrap();
        assert_eq!(cfg.view, LayoutView::Kanban);
        assert!(cfg.top_bar.enabled);
        assert!(!cfg.top_bar.show_cpu);
        assert_eq!(cfg.top_bar.title.as_deref(), Some("Ops Deck"));
        assert_eq!(cfg.top_bar.quick_links.len(), 3);
        assert!(cfg.sidebar.compact);
        assert_eq!(cfg.sidebar.width, Some(260));
        // deduplicated preserving order
        assert_eq!(cfg.kanban.columns, vec![KanbanColumn::NeedsYou, KanbanColumn::Working]);
        assert_eq!(cfg.accent.as_deref(), Some("#3a7fe0"));
    }

    #[test]
    fn invalid_json_gracefully_falls_back_with_error() {
        let home = temp_home("bad-json");
        fs::create_dir_all(config_dir(&home)).unwrap();
        fs::write(layout_path(&home), "{ not valid json").unwrap();
        let st = read_state(&home);
        assert_eq!(st.config, LayoutConfig::default());
        assert!(st.custom);
        assert!(st.error.as_deref().unwrap_or("").contains("invalid JSON"));
        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn invalid_urls_are_rejected() {
        for bad in [
            "javascript:alert(1)",
            "file:///etc/passwd",
            "ftp://example.com/file",
            "data:text/html,hi",
            "https://user:pass@evil.example/",
            "https://example.com/a b",
            "https://",
            "omher://",
            "omher://../etc/passwd",
            "mailto:ops@example.com",
        ] {
            let raw = serde_json::json!({
                "version": 1,
                "topBar": {
                    "enabled": true,
                    "quickLinks": [{ "label": "Bad", "url": bad }]
                }
            })
            .to_string();
            assert!(parse_config(&raw).is_err(), "expected rejection for {bad}");
        }
        assert!(valid_quick_link_url("https://example.com/path?a=1#b"));
        assert!(valid_quick_link_url("http://127.0.0.1:8080"));
        assert!(valid_quick_link_url("omher://terminal/abcdefgh23"));
    }

    #[test]
    fn accent_validation_accepts_only_six_digit_hex() {
        assert_eq!(parse_config(r##"{"version":1,"accent":"#aAbB09"}"##).unwrap().accent.as_deref(), Some("#aAbB09"));
        assert_eq!(parse_config(r#"{"version":1,"accent":""}"#).unwrap().accent, None);
        for bad in ["#fff", "ff00aa", "#12345g", "red", "rgb(1,2,3)", "#1234567"] {
            let raw = serde_json::json!({"version": 1, "accent": bad}).to_string();
            assert!(parse_config(&raw).is_err(), "expected invalid accent for {bad}");
        }
    }

    #[test]
    fn sidebar_width_is_clamped_to_180_480() {
        let too_small = parse_config(r#"{"version":1,"sidebar":{"width":50}}"#).unwrap();
        assert_eq!(too_small.sidebar.width, Some(SIDEBAR_MIN));
        let too_big = parse_config(r#"{"version":1,"sidebar":{"width":1200}}"#).unwrap();
        assert_eq!(too_big.sidebar.width, Some(SIDEBAR_MAX));
        let in_range = parse_config(r#"{"version":1,"sidebar":{"width":320}}"#).unwrap();
        assert_eq!(in_range.sidebar.width, Some(320));
    }

    #[test]
    fn atomic_write_permissions_guide_and_reset() {
        let home = temp_home("write-reset");
        let mut cfg = LayoutConfig::default();
        cfg.view = LayoutView::FocusTerminals;
        cfg.top_bar.enabled = true;
        cfg.sidebar.width = Some(999);
        cfg.accent = Some("#1d9160".into());

        let written = write_config(&home, cfg).unwrap();
        assert!(written.custom);
        assert!(written.error.is_none());
        assert_eq!(written.config.view, LayoutView::FocusTerminals);
        assert_eq!(written.config.sidebar.width, Some(SIDEBAR_MAX));

        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = fs::metadata(layout_path(&home)).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600);
        }

        let reread = read_state(&home);
        assert_eq!(reread.config, written.config);
        assert!(reread.custom);

        let guide = write_guide(&home).unwrap();
        assert!(Path::new(&guide).is_file());
        assert!(fs::read_to_string(&guide).unwrap().contains("~/.omher/layout.json"));

        let reset = reset_config(&home).unwrap();
        assert!(!reset.custom);
        assert!(reset.error.is_none());
        assert_eq!(reset.config, LayoutConfig::default());
        assert!(!layout_path(&home).exists());

        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn oversize_file_and_outside_symlink_are_rejected() {
        let home = temp_home("guards");
        fs::create_dir_all(config_dir(&home)).unwrap();
        fs::write(layout_path(&home), vec![b' '; (MAX_FILE as usize) + 16]).unwrap();
        let big = read_state(&home);
        assert_eq!(big.config, LayoutConfig::default());
        assert!(big.error.as_deref().unwrap_or("").contains("exceeds"));
        let _ = fs::remove_file(layout_path(&home));

        #[cfg(unix)]
        {
            let outside = temp_home("outside");
            let secret = outside.join("secret.json");
            fs::write(&secret, r#"{"version":1,"view":"kanban"}"#).unwrap();
            std::os::unix::fs::symlink(&secret, layout_path(&home)).unwrap();
            let linked = read_state(&home);
            assert_eq!(linked.config, LayoutConfig::default());
            assert!(linked.error.as_deref().unwrap_or("").contains("outside home"));
            let _ = fs::remove_dir_all(&outside);
        }

        let _ = fs::remove_dir_all(&home);
    }
}
