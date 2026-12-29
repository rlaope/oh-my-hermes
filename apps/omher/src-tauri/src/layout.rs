//! Shape by Asking: live workspace layout customization via `~/.omher/layout.json`.
//!
//! Users or their coding agents (Hermes, Claude Code, Codex) can reshape omher's layout,
//! Kanban view, top Live Ops bar, sidebar density, quick links, and accent color by editing
//! `~/.omher/layout.json`. omher validates the file (64 KiB max, owner-only, refusing symlinks
//! on `~/.omher` and its layout files), falls back safely to defaults on any error, and hot-reloads
//! the UI via the `omher-layout-changed` event with zero restart.

use std::collections::HashSet;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use tauri::{AppHandle, Emitter, State};

/// Event emitted to the frontend whenever `~/.omher/layout.json` changes.
pub const EVENT: &str = "omher-layout-changed";

/// Maximum accepted size of `~/.omher/layout.json` (64 KiB).
pub const MAX_FILE: u64 = 64 * 1024;

/// Clamped bounds for `sidebar.width` (px).
pub const SIDEBAR_MIN: u32 = 180;
pub const SIDEBAR_MAX: u32 = 480;

/// Clamped bounds for global UI `zoom` scale factor.
pub const ZOOM_MIN: f64 = 0.75;
pub const ZOOM_MAX: f64 = 1.25;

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
    \"width\": 248,
    \"mode\": \"classic\",
    \"rail\": false
  },
  \"kanban\": {
    \"columns\": [\"working\", \"needs_you\", \"done\"]
  },
  \"accent\": \"#f07cc4\",
  \"zoom\": 1.0
}
```

## Field Rules
- `version`: must be `1`.
- `view`: `\"default\"` | `\"kanban\"` | `\"focus-terminals\"` | `lead` (default `\"default\"`).
- `lead`: optional `pinnedBot` (profile or peer:profile), `multiBotScope` (all-tracked-local or lead-only), `openTarget` (peek or replace), `peekWidth` (320..640, default 400), `quietThreadToasts` (default true), `untrackedBots` (max 64) and `untrackedSpaces` (max 128 opaque ids). Presentation only.
- `topBar.enabled`: boolean — shows the live Ops top bar (working/needs-you counts, CPU/Disk chips, quick links, Reset).
- `topBar.showWorkingCount`, `topBar.showCpu`, `topBar.showDisk`: booleans (default `true`).
- `topBar.title`: optional short label (max 80 chars).
- `topBar.quickLinks`: up to 12 items `{ \"label\", \"url\" }`. URLs must use `http://`, `https://`, or `omher://` only.
- `sidebar.hidden`: boolean (default `false`).
- `sidebar.compact`: boolean (default `false`).
- `sidebar.width`: optional integer px, automatically clamped to `180..480`.
- `sidebar.mode`: `\"classic\"` | `\"spaces-agents\"` (default `\"classic\"`) — `\"spaces-agents\"` organizes folders into Space badges with nested Git worktrees and agent rows.
- `sidebar.rail`: boolean (default `false`) — enables the 36px Hyprland-style Space Rail (`1..9`).
- `kanban.columns`: ordered non-empty subset of `[\"working\", \"needs_you\", \"done\"]`.
- `accent`: optional 6-digit hex color matching `^#[0-9a-fA-F]{6}$`.
- `zoom`: optional UI scale factor, automatically clamped to `0.75..1.25` (e.g. `0.85` makes the whole desktop compact).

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

### 2. Focus Terminals (Compact Sidebar + Accent + Zoom)
```json
{
  \"version\": 1,
  \"view\": \"focus-terminals\",
  \"topBar\": { \"enabled\": true, \"title\": \"Focus\", \"quickLinks\": [] },
  \"sidebar\": { \"hidden\": false, \"compact\": true, \"width\": 210 },
  \"accent\": \"#5ea2f5\",
  \"zoom\": 0.9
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
    Lead,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum LeadScope {
    #[default]
    AllTrackedLocal,
    LeadOnly,
}

#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum OpenTarget {
    #[default]
    Peek,
    Replace,
}

fn default_peek_width() -> u32 {
    400
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct LeadConfig {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pinned_bot: Option<String>,
    #[serde(default)]
    pub multi_bot_scope: LeadScope,
    #[serde(default)]
    pub open_target: OpenTarget,
    #[serde(default = "default_peek_width")]
    pub peek_width: u32,
    #[serde(default = "default_true")]
    pub quiet_thread_toasts: bool,
    #[serde(default)]
    pub untracked_spaces: Vec<String>,
    #[serde(default)]
    pub untracked_bots: Vec<String>,
}

impl LeadConfig {
    fn valid(&self) -> bool {
        let slug = |s: &str| {
            (1..=64).contains(&s.len())
                && s.as_bytes()[0].is_ascii_alphanumeric()
                && s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_'))
        };
        let bot = |s: &String| s.split(':').count() <= 2 && s.split(':').all(slug);
        (320..=640).contains(&self.peek_width)
            && self.pinned_bot.iter().all(bot)
            && self.untracked_bots.len() <= 64
            && self.untracked_bots.iter().all(bot)
            && self.untracked_spaces.len() <= 128
            && self.untracked_spaces.iter().all(|s| slug(s))
    }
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

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum SidebarMode {
    #[default]
    Classic,
    SpacesAgents,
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
    #[serde(default)]
    pub mode: SidebarMode,
    #[serde(default)]
    pub rail: bool,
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

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct LayoutConfig {
    #[serde(default = "default_version")]
    pub version: u32,
    #[serde(default)]
    pub view: LayoutView,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub lead: Option<LeadConfig>,
    #[serde(default)]
    pub top_bar: TopBarConfig,
    #[serde(default)]
    pub sidebar: SidebarConfig,
    #[serde(default)]
    pub kanban: KanbanConfig,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub accent: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub zoom: Option<f64>,
}

impl Default for LayoutConfig {
    fn default() -> Self {
        Self {
            version: 1,
            view: LayoutView::Default,
            lead: None,
            top_bar: TopBarConfig::default(),
            sidebar: SidebarConfig::default(),
            kanban: KanbanConfig::default(),
            accent: None,
            zoom: None,
        }
    }
}

/// Snapshot returned by `layout_read`, `layout_write`, `layout_reset`, and `omher-layout-changed`.
#[derive(Clone, Debug, PartialEq, Serialize)]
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
        if self.lead.as_ref().is_some_and(|lead| !lead.valid()) {
            return Err("invalid lead preferences".into());
        }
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

        // Global UI zoom: optional finite scale factor clamped to 0.75..=1.25
        self.zoom = match self.zoom {
            None => None,
            Some(z) => {
                if !z.is_finite() {
                    return Err("zoom must be a finite number (0.75..1.25)".into());
                }
                let clamped = z.clamp(ZOOM_MIN, ZOOM_MAX);
                Some((clamped * 100.0).round() / 100.0)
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

#[cfg(windows)]
pub(crate) fn is_reparse_point(meta: &fs::Metadata) -> bool {
    use std::os::windows::fs::MetadataExt;
    const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x0400;
    (meta.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT) != 0
}

#[cfg(not(windows))]
pub(crate) fn is_reparse_point(_meta: &fs::Metadata) -> bool {
    false
}

/// Refuse symlinks / Windows reparse points (junctions) and non-directories on `~/.omher` outright.
fn ensure_safe_dir(home: &Path) -> Result<PathBuf, String> {
    let dir = config_dir(home);
    match fs::symlink_metadata(&dir) {
        Ok(meta) => {
            if meta.file_type().is_symlink() || is_reparse_point(&meta) {
                return Err("config directory ~/.omher must not be a symlink".into());
            }
            if !meta.is_dir() {
                return Err("config directory ~/.omher is not a directory".into());
            }
            Ok(dir)
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(dir),
        Err(e) => Err(format!("cannot inspect config directory: {e}")),
    }
}

/// Refuse symlinks / Windows reparse points on both `~/.omher` and `path` (e.g. `layout.json` or `LAYOUT_AGENTS.md`).
pub(crate) fn ensure_safe_target(home: &Path, path: &Path) -> Result<(), String> {
    ensure_safe_dir(home)?;
    match fs::symlink_metadata(path) {
        Ok(meta) => {
            if meta.file_type().is_symlink() || is_reparse_point(&meta) {
                return Err("layout file must not be a symlink".into());
            }
            if !meta.is_file() {
                return Err("layout path is not a regular file".into());
            }
            Ok(())
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("cannot inspect layout file: {e}")),
    }
}

/// Open a regular file without following symlinks or blocking on FIFOs/special files.
pub(crate) fn open_regular_no_follow(path: &Path) -> Result<fs::File, String> {
    let mut opts = fs::OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        const FILE_FLAG_OPEN_REPARSE_POINT: u32 = 0x0020_0000;
        opts.custom_flags(FILE_FLAG_OPEN_REPARSE_POINT);
    }
    let file = opts.open(path).map_err(|e| {
        #[cfg(unix)]
        if e.raw_os_error() == Some(libc::ELOOP) {
            return "layout file must not be a symlink".to_string();
        }
        format!("could not read layout file: {e}")
    })?;
    let meta = file.metadata().map_err(|e| format!("cannot stat layout file: {e}"))?;
    if !meta.is_file() || is_reparse_point(&meta) {
        return Err("layout path is not a regular file".into());
    }
    Ok(file)
}

/// Parse and validate a JSON string into a normalized [`LayoutConfig`].
/// Strips an optional UTF-8 BOM (common when edited with Windows Notepad / PowerShell 5.1).
pub fn parse_config(text: &str) -> Result<LayoutConfig, String> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let raw: LayoutConfig = serde_json::from_str(text).map_err(|e| format!("invalid JSON: {e}"))?;
    raw.validate_and_normalize()
}

/// Read and validate `~/.omher/layout.json`, falling back safely to defaults on any error.
pub fn read_state(home: &Path) -> LayoutState {
    let path = layout_path(home);
    let path_str = path.to_string_lossy().into_owned();

    if let Err(err) = ensure_safe_dir(home) {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(err),
        };
    }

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

    if meta.file_type().is_symlink() {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some("layout file must not be a symlink".into()),
        };
    }
    if !meta.is_file() {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some("layout path is not a regular file".into()),
        };
    }

    let file = match open_regular_no_follow(&path) {
        Ok(f) => f,
        Err(err) => {
            return LayoutState {
                config: LayoutConfig::default(),
                custom: true,
                path: path_str,
                error: Some(err),
            };
        }
    };

    let file_len = match file.metadata() {
        Ok(m) => m.len(),
        Err(e) => {
            return LayoutState {
                config: LayoutConfig::default(),
                custom: true,
                path: path_str,
                error: Some(format!("cannot stat layout file: {e}")),
            };
        }
    };
    if file_len > MAX_FILE {
        return LayoutState {
            config: LayoutConfig::default(),
            custom: true,
            path: path_str,
            error: Some(format!("layout file exceeds {MAX_FILE} bytes")),
        };
    }

    let mut buf = Vec::new();
    if let Err(e) = file.take(MAX_FILE + 1).read_to_end(&mut buf) {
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

/// `~/.omher` is there and is a folder of its own, never a link; made for the owner alone when it is not.
pub(crate) fn ensure_dir_owner_only(home: &Path) -> Result<(), String> {
    let dir = ensure_safe_dir(home)?;
    if !dir.exists() {
        fs::create_dir_all(&dir).map_err(|e| format!("could not create {}: {e}", dir.display()))?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let _ = fs::set_permissions(&dir, fs::Permissions::from_mode(0o700));
        }
        ensure_safe_dir(home)?;
    }
    Ok(())
}

/// Write `body` atomically to `target` (temp file + rename, mode `0o600` on Unix).
pub(crate) fn atomic_write_owner_only(home: &Path, target: &Path, body: &[u8]) -> Result<(), String> {
    ensure_safe_target(home, target)?;
    ensure_dir_owner_only(home)?;
    let dir = config_dir(home);
    let name = target.file_name().and_then(|n| n.to_str()).unwrap_or("layout.json");
    let seq = TMP_SEQ.fetch_add(1, Ordering::Relaxed);
    let tmp = dir.join(format!(".{name}.tmp.{}.{seq}", std::process::id()));
    let _ = fs::remove_file(&tmp);
    let mut open = fs::OpenOptions::new();
    // create_new + O_NOFOLLOW prevents following a pre-existing symlink at the temp path.
    open.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600).custom_flags(libc::O_NOFOLLOW);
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
    ensure_safe_target(home, target).inspect_err(|_| {
        let _ = fs::remove_file(&tmp);
    })?;
    #[cfg(windows)]
    let rename_res = {
        let mut last_err = None;
        let mut ok = false;
        for attempt in 0..8 {
            match fs::rename(&tmp, target) {
                Ok(()) => {
                    ok = true;
                    break;
                }
                Err(e)
                    if matches!(
                        e.kind(),
                        std::io::ErrorKind::PermissionDenied | std::io::ErrorKind::AlreadyExists
                    ) || matches!(e.raw_os_error(), Some(5) | Some(32)) =>
                {
                    last_err = Some(e);
                    std::thread::sleep(Duration::from_millis(15 * (attempt + 1)));
                }
                Err(e) => {
                    last_err = Some(e);
                    break;
                }
            }
        }
        if ok {
            Ok(())
        } else {
            Err(last_err.unwrap())
        }
    };
    #[cfg(not(windows))]
    let rename_res = fs::rename(&tmp, target);
    rename_res.map_err(|e| {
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
    // The file may have changed since the last watcher event. Only Reset can discard an invalid layout.
    if let Some(err) = read_state(home).error {
        return Err(err);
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
    ensure_safe_target(home, &path)?;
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
// Lightweight file stamp (mtime + len + Unix ino/ctime + SHA-256 content hash) poller
// ---------------------------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq, Eq)]
enum FileStamp {
    /// No file has it ([`file_stamp`] never gives it): the next poll reads the file.
    Unknown,
    Missing,
    Rejected(String),
    File {
        modified: Option<SystemTime>,
        len: u64,
        unix_meta: Option<(u64, i64, i64)>,
        digest: Option<[u8; 32]>,
    },
}

fn file_stamp(home: &Path) -> FileStamp {
    if let Err(err) = ensure_safe_dir(home) {
        return FileStamp::Rejected(err);
    }
    let path = layout_path(home);
    let meta = match fs::symlink_metadata(&path) {
        Ok(m) => m,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return FileStamp::Missing,
        Err(e) => return FileStamp::Rejected(e.to_string()),
    };
    if meta.file_type().is_symlink() {
        return FileStamp::Rejected("layout file must not be a symlink".into());
    }
    if !meta.is_file() {
        return FileStamp::Rejected("layout path is not a regular file".into());
    }
    let file = match open_regular_no_follow(&path) {
        Ok(f) => f,
        Err(err) => return FileStamp::Rejected(err),
    };
    let fmeta = match file.metadata() {
        Ok(m) => m,
        Err(e) => return FileStamp::Rejected(e.to_string()),
    };
    let len = fmeta.len();
    #[cfg(unix)]
    let unix_meta = {
        use std::os::unix::fs::MetadataExt;
        Some((fmeta.ino(), fmeta.ctime(), fmeta.ctime_nsec()))
    };
    #[cfg(not(unix))]
    let unix_meta = None;
    let digest = if len <= MAX_FILE {
        let mut buf = Vec::with_capacity(len as usize);
        match file.take(MAX_FILE + 1).read_to_end(&mut buf) {
            Ok(_) if buf.len() as u64 <= MAX_FILE => {
                let hash: [u8; 32] = Sha256::digest(&buf).into();
                Some(hash)
            }
            _ => None,
        }
    } else {
        None
    };
    FileStamp::File {
        modified: fmeta.modified().ok(),
        len,
        unix_meta,
        digest,
    }
}

struct WatchState {
    stamp: FileStamp,
    last: LayoutState,
}

/// Managed app state for the lightweight `~/.omher/layout.json` poller.
pub struct LayoutWatcher {
    stop: Arc<AtomicBool>,
    state: Arc<Mutex<WatchState>>,
    io_lock: Arc<Mutex<()>>,
}

impl LayoutWatcher {
    /// Start polling `~/.omher/layout.json` every 1s for external edits.
    pub fn start(app: AppHandle, home: Option<PathBuf>) -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let io_lock = Arc::new(Mutex::new(()));
        let initial = match &home {
            Some(h) => WatchState {
                stamp: file_stamp(h),
                last: read_state(h),
            },
            None => WatchState {
                stamp: FileStamp::Missing,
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
            let lock = Arc::clone(&io_lock);
            let _ = std::thread::Builder::new().name("omher-layout".into()).spawn(move || {
                while !stop_flag.load(Ordering::Relaxed) {
                    std::thread::sleep(POLL_EVERY);
                    if stop_flag.load(Ordering::Relaxed) {
                        break;
                    }
                    let (next_stamp, next_state) = {
                        let _io = lock.lock().unwrap();
                        let stamp = file_stamp(&home);
                        let changed = {
                            let guard = shared.lock().unwrap();
                            guard.stamp != stamp
                        };
                        if !changed {
                            continue;
                        }
                        (stamp, read_state(&home))
                    };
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
        Self { stop, state, io_lock }
    }

    /// Stop the polling thread on app quit.
    pub fn quit(&self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

/// Save or reset the layout through `change` and cache what it left, for the poller. Something else may edit the file
/// right after: the stamp is kept only when the file, read after it was taken, still holds what `change` left.
/// Otherwise the next poll reads the file and reports the edit.
fn change_layout(home: &Path, shared: &Mutex<WatchState>, change: impl FnOnce(&Path) -> Result<LayoutState, String>) -> Result<LayoutState, String> {
    let next = change(home)?;
    let stamp = Some(file_stamp(home)).filter(|_| read_state(home) == next).unwrap_or(FileStamp::Unknown);
    let mut guard = shared.lock().unwrap();
    guard.stamp = stamp;
    guard.last = next.clone();
    Ok(next)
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
    let io_lock = Arc::clone(&watcher.io_lock);
    let shared = Arc::clone(&watcher.state);
    let state = tauri::async_runtime::spawn_blocking(move || {
        let _io = io_lock.lock().unwrap();
        change_layout(&home, &shared, |h| write_config(h, config))
    })
    .await
    .map_err(|e| e.to_string())??;
    let _ = app.emit(EVENT, state.clone());
    Ok(state)
}

#[tauri::command]
pub async fn layout_reset(app: AppHandle, watcher: State<'_, LayoutWatcher>) -> Result<LayoutState, String> {
    let home = crate::user_home()?;
    let io_lock = Arc::clone(&watcher.io_lock);
    let shared = Arc::clone(&watcher.state);
    let state = tauri::async_runtime::spawn_blocking(move || {
        let _io = io_lock.lock().unwrap();
        change_layout(&home, &shared, reset_config)
    })
    .await
    .map_err(|e| e.to_string())??;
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
    fn settings_cannot_replace_an_invalid_layout_until_reset() {
        let home = temp_home("invalid-edit");
        fs::create_dir_all(config_dir(&home)).unwrap();
        let original = r##"{"version":1,"view":"kanban","accent":"#BAD"}"##;
        fs::write(layout_path(&home), original).unwrap();
        let mut fallback = read_state(&home).config;
        fallback.sidebar.compact = true;
        assert!(write_config(&home, fallback).is_err());
        assert_eq!(fs::read_to_string(layout_path(&home)).unwrap(), original);
        assert!(!reset_config(&home).unwrap().custom);
        assert!(write_config(&home, LayoutConfig::default()).is_ok());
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
    fn lead_is_opt_in_and_only_accepts_bounded_identifiers() {
        let cfg = parse_config(r#"{"view":"lead","lead":{"pinnedBot":"desk:coder"}}"#).unwrap();
        assert_eq!(cfg.view, LayoutView::Lead);
        assert_eq!(cfg.lead.as_ref().unwrap().peek_width, 400);
        assert_eq!(parse_config(&serde_json::to_string(&cfg).unwrap()).unwrap(), cfg);
        for bad in [
            r#"{"pinnedBot":"../other"}"#,
            r#"{"untrackedSpaces":["/private"]}"#,
            r#"{"multiBotScope":"everything"}"#,
            r#"{"peekWidth":319}"#,
            r#"{"quietThreadToasts":1}"#,
            r#"{"unknown":true}"#,
        ] {
            assert!(parse_config(&format!(r#"{{"lead":{bad}}}"#)).is_err());
        }
        let too_many = serde_json::json!({"lead": {"untrackedBots": vec!["bot"; 65]}});
        assert!(parse_config(&too_many.to_string()).is_err());
    }

    #[test]
    fn sidebar_mode_and_rail_are_backward_compatible_and_validated() {
        // Legacy payload without mode/rail deserializes identically with Classic + rail: false
        let legacy = parse_config(r#"{"version":1,"sidebar":{"hidden":false,"compact":true,"width":240}}"#).unwrap();
        assert_eq!(legacy.sidebar.mode, SidebarMode::Classic);
        assert!(!legacy.sidebar.rail);

        // New fields parse and round-trip in kebab-case / camelCase
        let spaces = parse_config(r#"{"version":1,"sidebar":{"mode":"spaces-agents","rail":true}}"#).unwrap();
        assert_eq!(spaces.sidebar.mode, SidebarMode::SpacesAgents);
        assert!(spaces.sidebar.rail);
        let serialized = serde_json::to_string(&spaces).unwrap();
        assert!(serialized.contains(r#""mode":"spaces-agents""#));
        assert!(serialized.contains(r#""rail":true"#));
        assert_eq!(parse_config(&serialized).unwrap(), spaces);

        // Invalid sidebar.mode is rejected
        assert!(parse_config(r#"{"version":1,"sidebar":{"mode":"unknown"}}"#).is_err());
        assert!(parse_config(r#"{"version":1,"sidebar":{"mode":"spaces_agents"}}"#).is_err());

        // LAYOUT_GUIDE documents both fields
        assert!(LAYOUT_GUIDE.contains("sidebar.mode"));
        assert!(LAYOUT_GUIDE.contains("spaces-agents"));
        assert!(LAYOUT_GUIDE.contains("sidebar.rail"));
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
    fn oversize_file_and_symlinks_are_rejected() {
        let home = temp_home("guards");
        fs::create_dir_all(config_dir(&home)).unwrap();
        fs::write(layout_path(&home), vec![b' '; (MAX_FILE as usize) + 16]).unwrap();
        let big = read_state(&home);
        assert_eq!(big.config, LayoutConfig::default());
        assert!(big.error.as_deref().unwrap_or("").contains("exceeds"));
        let _ = fs::remove_file(layout_path(&home));

        #[cfg(unix)]
        {
            // Outside-home symlink at layout.json is rejected on read, write, and reset.
            let outside = temp_home("outside");
            let secret = outside.join("secret.json");
            fs::write(&secret, r#"{"version":1,"view":"kanban"}"#).unwrap();
            std::os::unix::fs::symlink(&secret, layout_path(&home)).unwrap();
            let linked = read_state(&home);
            assert_eq!(linked.config, LayoutConfig::default());
            assert!(linked.error.as_deref().unwrap_or("").contains("symlink"));
            assert!(write_config(&home, LayoutConfig::default()).is_err());
            assert!(reset_config(&home).is_err());
            let _ = fs::remove_file(layout_path(&home));
            let _ = fs::remove_dir_all(&outside);

            // Even an in-home symlink at layout.json or LAYOUT_AGENTS.md is refused outright.
            let in_home_target = home.join("other.json");
            fs::write(&in_home_target, r#"{"version":1,"view":"kanban"}"#).unwrap();
            std::os::unix::fs::symlink(&in_home_target, layout_path(&home)).unwrap();
            let in_home_read = read_state(&home);
            assert_eq!(in_home_read.config, LayoutConfig::default());
            assert!(in_home_read.error.as_deref().unwrap_or("").contains("symlink"));
            assert!(write_config(&home, LayoutConfig::default()).is_err());
            assert!(reset_config(&home).is_err());
            let _ = fs::remove_file(layout_path(&home));

            let guide_target = home.join("guide.md");
            fs::write(&guide_target, "old").unwrap();
            std::os::unix::fs::symlink(&guide_target, guide_path(&home)).unwrap();
            assert!(write_guide(&home).is_err());
            assert_eq!(fs::read_to_string(&guide_target).unwrap(), "old");
        }

        let _ = fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    #[test]
    fn symlinked_config_dir_is_rejected_on_read_write_guide_and_reset() {
        let home = temp_home("symlink-dir");
        let real_target = home.join("real-omher");
        fs::create_dir_all(&real_target).unwrap();
        let target_layout = real_target.join("layout.json");
        fs::write(&target_layout, r#"{"version":1,"view":"kanban"}"#).unwrap();
        std::os::unix::fs::symlink(&real_target, config_dir(&home)).unwrap();

        let read = read_state(&home);
        assert_eq!(read.config, LayoutConfig::default());
        assert!(read.custom);
        assert!(read.error.as_deref().unwrap_or("").contains("symlink"));

        let write_err = write_config(&home, LayoutConfig::default()).unwrap_err();
        assert!(write_err.contains("symlink"), "unexpected write err: {write_err}");

        let guide_err = write_guide(&home).unwrap_err();
        assert!(guide_err.contains("symlink"), "unexpected guide err: {guide_err}");

        let reset_err = reset_config(&home).unwrap_err();
        assert!(reset_err.contains("symlink"), "unexpected reset err: {reset_err}");
        // Target file inside symlinked directory was never touched or deleted.
        assert!(target_layout.is_file());

        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn file_stamp_detects_same_length_same_second_edits() {
        let home = temp_home("stamp");
        fs::create_dir_all(config_dir(&home)).unwrap();
        let path = layout_path(&home);

        fs::write(&path, r##"{"version":1,"accent":"#111111"}"##).unwrap();
        let stamp_a = file_stamp(&home);

        // Overwrite in place with exact same byte length inside the same second.
        fs::write(&path, r##"{"version":1,"accent":"#222222"}"##).unwrap();
        let stamp_b = file_stamp(&home);

        assert_ne!(stamp_a, stamp_b);
        let _ = fs::remove_dir_all(&home);
    }

    #[test]
    fn zoom_is_clamped_and_documented() {
        let low = parse_config(r#"{"version":1,"zoom":0.2}"#).unwrap();
        assert_eq!(low.zoom, Some(ZOOM_MIN));
        let high = parse_config(r#"{"version":1,"zoom":2.4}"#).unwrap();
        assert_eq!(high.zoom, Some(ZOOM_MAX));
        let mid = parse_config(r#"{"version":1,"zoom":0.854}"#).unwrap();
        assert_eq!(mid.zoom, Some(0.85));
        let none = parse_config(r#"{"version":1}"#).unwrap();
        assert_eq!(none.zoom, None);
        assert!(LAYOUT_GUIDE.contains("\"zoom\""));
        assert!(LAYOUT_GUIDE.contains("0.75..1.25"));
    }

    #[test]
    fn parse_config_accepts_windows_utf8_bom() {
        let bom_json = "\u{feff}{\"version\":1,\"sidebar\":{\"mode\":\"spaces-agents\",\"rail\":true}}";
        let cfg = parse_config(bom_json).expect("BOM-prefixed layout.json should parse cleanly");
        assert_eq!(cfg.sidebar.mode, SidebarMode::SpacesAgents);
        assert!(cfg.sidebar.rail);
    }

    /// The file is replaced or removed by something else right after omher saved or reset it: the cached layout never
    /// goes under the stamp of a file it does not describe, so the next poll reads that file.
    #[test]
    fn an_edit_during_save_or_reset_is_left_for_the_next_poll() {
        for (reset, edit) in [(false, ""), (false, "kanban"), (false, "removed"), (true, ""), (true, "kanban")] {
            let home = temp_home("stamp");
            if reset {
                write_config(&home, LayoutConfig::default()).unwrap();
            }
            let shared = Mutex::new(WatchState { stamp: file_stamp(&home), last: read_state(&home) });
            let saved = change_layout(&home, &shared, |h| {
                let next = if reset { reset_config(h) } else { write_config(h, LayoutConfig::default()) };
                match edit {
                    "kanban" => {
                        fs::write(h.join("edit.json"), r#"{"version":1,"view":"kanban"}"#).unwrap();
                        fs::rename(h.join("edit.json"), layout_path(h)).unwrap();
                    }
                    "removed" => fs::remove_file(layout_path(h)).unwrap(),
                    _ => {}
                }
                next
            })
            .unwrap();
            assert_eq!(saved.config.view, LayoutView::Default);
            let cache = shared.lock().unwrap();
            let same = cache.stamp == file_stamp(&home);
            assert!(!same || cache.last == read_state(&home), "reset={reset} edit={edit:?}: the stamp is the edited file's, the cached layout is not");
            // nothing else touched it: the next poll has nothing to read
            assert!(same || !edit.is_empty(), "reset={reset}");
            drop(cache);
            let _ = fs::remove_dir_all(&home);
        }
    }
}
