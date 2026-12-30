//! Terminal themes as files (rule 120): a folder `~/.omher/term-themes/<id>/` holding `theme.json` and the
//! picture it names, which a person (Settings › Terminal) and an agent edit alike. This module is the one check such a file goes
//! through: the page hears only what passed, and the reason for what did not ([`Problem`]: the field, what is wrong,
//! what is accepted). A theme is data: no code, no address, no path, and nothing outside its own folder is ever read.
//!
//! The person picks a picture in the system's own dialog, which this module opens, so the page never names a path; the
//! page draws it again and hands back a JPEG, which is what the folder keeps. A thread looks at the folders once a
//! second, as layout.rs does for its file, and tells the page when something in them changed.
use crate::bundled_themes::{self, Bundled};
use crate::layout;
use serde::Serialize;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fmt;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};
use tauri::{AppHandle, Emitter};

/// Something under `~/.omher/term-themes`, or the choice of a theme, changed: the page reads both again.
pub const EVENT: &str = "omher-term-themes-changed";
/// The largest `theme.json`: a full one is about 1 KB.
pub const MAX_FILE: u64 = 16 * 1024;
/// Folders looked at, by name; the rest are left alone.
pub const MAX_THEMES: usize = 200;
/// The largest file taken from the dialog, and the most pixels it may have: the page decodes it at 4 bytes a pixel.
pub const MAX_PICK_BYTES: u64 = 40 * 1024 * 1024;
pub const MAX_PICK_PIXELS: u64 = 80_000_000;
/// The same for a picture in a theme's folder, which is decoded at every start.
pub const MAX_PICTURE_BYTES: u64 = 12 * 1024 * 1024;
pub const MAX_PICTURE_PIXELS: u64 = 40_000_000;
/// The longest side of a picture the page hands back.
pub const MAX_SIDE: u32 = 2560;
/// What the dialog lists.
pub const EXTENSIONS: [&str; 4] = ["png", "jpg", "jpeg", "webp"];
const POLL_EVERY: Duration = Duration::from_secs(1);

/// The colours a theme may set: the screen's, the sixteen ANSI ones and the line between split panes.
pub const COLORS: [&str; 23] = [
    "foreground", "background", "cursor", "cursorAccent", "selectionBackground", "selectionForeground",
    "black", "red", "green", "yellow", "blue", "magenta", "cyan", "white",
    "brightBlack", "brightRed", "brightGreen", "brightYellow", "brightBlue", "brightMagenta", "brightCyan", "brightWhite",
    "border",
];
const FIELDS: [&str; 14] = [
    "version", "id", "name", "author", "license", "kind", "colors", "background",
    "fontFamily", "fontSize", "lineHeight", "cursorStyle", "cursorBlink", "padding",
];
const FITS: [&str; 3] = ["cover", "contain", "tile"];
const SOFTENS: [&str; 3] = ["none", "light", "strong"];
const VEIL: (f64, f64, f64) = (0.0, 0.95, 0.8);

/// What the page is told when the picked file cannot be used; it has its own words for it.
const UNUSABLE: &str = "not a usable picture";
const UNAVAILABLE: &str = "theme unavailable";
/// `save` refused because the file is not the one the change was made from, or the new theme's folder is there.
pub const CHANGED: &str = "changed";
pub const EXISTS: &str = "exists";

// ---- the format --------------------------------------------------------------------------------

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(tag = "type", rename_all = "lowercase")]
pub enum Background {
    None,
    Gradient { from: String, to: String, angle: u64, veil: f64 },
    Image { file: String, fit: String, soften: String, veil: f64 },
}

/// A checked `theme.json`, version 1. What the file leaves out and has a default is filled in; a look field it leaves
/// out stays out, and the person's own setting holds.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Theme {
    pub version: u32,
    pub id: String,
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub author: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub license: Option<String>,
    pub kind: String,
    #[serde(skip_serializing_if = "BTreeMap::is_empty")]
    pub colors: BTreeMap<String, String>,
    pub background: Background,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub font_family: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub font_size: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub line_height: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cursor_style: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cursor_blink: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub padding: Option<f64>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Wrong {
    Missing,
    Unknown,
    Refused,
}

/// Why a theme is not used: the field (`background.veil`), what is wrong with it and what is accepted there.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Problem {
    pub field: String,
    pub wrong: Wrong,
    pub accepted: String,
}

impl fmt::Display for Problem {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let Problem { field, wrong, accepted } = self;
        match wrong {
            Wrong::Missing => write!(f, "{field}: missing; add {accepted}"),
            Wrong::Unknown => write!(f, "{field}: not a field here; use {accepted}"),
            Wrong::Refused => write!(f, "{field}: not accepted; use {accepted}"),
        }
    }
}

/// Collects every problem of a file, so one look at it is enough to put it right.
#[derive(Default)]
struct Check(Vec<Problem>);

impl Check {
    fn say(&mut self, field: &str, wrong: Wrong, accepted: impl Into<String>) {
        self.0.push(Problem { field: field.into(), wrong, accepted: accepted.into() });
    }
    /// `v` as an object with no field outside `known`.
    fn object<'v>(&mut self, v: &'v Value, at: &str, known: &[&str]) -> Option<&'v Map<String, Value>> {
        let Some(o) = v.as_object() else {
            self.say(at, Wrong::Refused, "a JSON object");
            return None;
        };
        let prefix = if at == "theme.json" { String::new() } else { format!("{at}.") };
        for k in o.keys().filter(|k| !known.contains(&k.as_str())) {
            // a name from a file is shown to the person: printable and short
            let k: String = k.chars().filter(|c| !hidden(*c)).take(40).collect();
            self.say(&format!("{prefix}{k}"), Wrong::Unknown, known.join(", "));
        }
        Some(o)
    }
    /// The field when it is there and `read` takes it.
    fn may<T>(&mut self, v: Option<&Value>, at: &str, accepted: &str, read: impl Fn(&Value) -> Option<T>) -> Option<T> {
        let out = read(v?);
        if out.is_none() {
            self.say(at, Wrong::Refused, accepted);
        }
        out
    }
    fn must<T>(&mut self, v: Option<&Value>, at: &str, accepted: &str, read: impl Fn(&Value) -> Option<T>) -> Option<T> {
        if v.is_none() {
            self.say(at, Wrong::Missing, accepted);
        }
        self.may(v, at, accepted, read)
    }
    fn one(&mut self, v: Option<&Value>, at: &str, list: &[&str]) -> Option<String> {
        self.may(v, at, &list.join(", "), |v| one_of(v, list))
    }
    fn number(&mut self, v: Option<&Value>, at: &str, (min, max): (f64, f64)) -> Option<f64> {
        self.may(v, at, &format!("a number from {min} to {max}"), |v| v.as_f64().filter(|n| (min..=max).contains(n)))
    }
}

/// Characters that show as nothing or turn the text around them.
fn hidden(c: char) -> bool {
    c.is_control() || matches!(c, '\u{ad}' | '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}')
}
fn one_of(v: &Value, list: &[&str]) -> Option<String> {
    v.as_str().filter(|s| list.contains(s)).map(str::to_string)
}
fn text(v: &Value) -> Option<String> {
    v.as_str().filter(|s| !s.is_empty() && s.trim() == *s && s.chars().count() <= 80 && !s.chars().any(hidden)).map(str::to_string)
}
fn color(v: &Value) -> Option<String> {
    let s = v.as_str()?;
    (s.len() == 7 && s.starts_with('#') && s[1..].bytes().all(|b| b.is_ascii_hexdigit())).then(|| s.to_ascii_lowercase())
}
/// A name Windows keeps for a device, with or without an ending.
fn device(name: &str) -> bool {
    let stem = name.split('.').next().unwrap_or("").to_ascii_lowercase();
    matches!(stem.as_str(), "con" | "prn" | "aux" | "nul") || (stem.len() == 4 && (stem.starts_with("com") || stem.starts_with("lpt")) && stem.as_bytes()[3].is_ascii_digit())
}
pub fn valid_id(id: &str) -> bool {
    id.len() <= 64 && id.starts_with(|c: char| c.is_ascii_lowercase() || c.is_ascii_digit()) && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-') && !device(id)
}
/// A picture beside `theme.json`: a bare file name, never a path, an address or a hidden file.
fn valid_picture_name(s: &str) -> bool {
    s.len() <= 100
        && s.starts_with(|c: char| c.is_ascii_alphanumeric())
        && s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
        && s.rsplit_once('.').is_some_and(|(_, e)| EXTENSIONS.contains(&e.to_ascii_lowercase().as_str()))
        && !device(s)
}
/// The same characters a person may type in Settings (settings.ts `cleanTermFont`): it ends up in a stylesheet.
fn font(v: &Value) -> Option<String> {
    v.as_str().filter(|s| !s.trim().is_empty() && s.chars().count() <= 200 && s.chars().all(|c| c.is_alphanumeric() || " ,'\"._-".contains(c))).map(str::to_string)
}

const HEX: &str = "a colour like #1a2b3c";
const PICTURE_NAME: &str = "the bare name of a .png, .jpg, .jpeg or .webp file in the theme's folder, in letters, digits, dots, - and _";

fn background(c: &mut Check, v: Option<&Value>) -> Option<Background> {
    let Some(v) = v else { return Some(Background::None) };
    if !v.is_object() {
        c.say("background", Wrong::Refused, "a JSON object");
        return None;
    }
    const TYPES: [&str; 3] = ["none", "gradient", "image"];
    let kind = c.must(v.get("type"), "background.type", &TYPES.join(", "), |v| one_of(v, &TYPES))?;
    let known: &[&str] = match kind.as_str() {
        "gradient" => &["type", "from", "to", "angle", "veil"],
        "image" => &["type", "file", "fit", "soften", "veil"],
        _ => &["type"],
    };
    let o = c.object(v, "background", known)?;
    if kind == "none" {
        return Some(Background::None);
    }
    let veil = c.number(o.get("veil"), "background.veil", (VEIL.0, VEIL.1)).unwrap_or(VEIL.2);
    if kind == "gradient" {
        let from = c.must(o.get("from"), "background.from", HEX, color);
        let to = c.must(o.get("to"), "background.to", HEX, color);
        let angle = c.may(o.get("angle"), "background.angle", "a whole number from 0 to 360", |v| v.as_u64().filter(|n| *n <= 360)).unwrap_or(135);
        return Some(Background::Gradient { from: from?, to: to?, angle, veil });
    }
    let file = c.must(o.get("file"), "background.file", PICTURE_NAME, |v| v.as_str().filter(|s| valid_picture_name(s)).map(str::to_string));
    let fit = c.one(o.get("fit"), "background.fit", &FITS).unwrap_or_else(|| FITS[0].into());
    let soften = c.one(o.get("soften"), "background.soften", &SOFTENS).unwrap_or_else(|| SOFTENS[0].into());
    Some(Background::Image { file: file?, fit, soften, veil })
}

/// A theme for the folder `id`, or everything that is wrong with it. The picture it names is not looked at here.
pub fn validate(v: &Value, id: &str) -> Result<Theme, Vec<Problem>> {
    let mut c = Check::default();
    let theme = (|| {
        let o = c.object(v, "theme.json", &FIELDS)?;
        // another version's fields mean nothing here
        c.must(o.get("version"), "version", "1", |v| (v.as_u64() == Some(1)).then_some(1))?;
        c.must(o.get("id"), "id", &format!("\"{id}\", the name of its folder"), |v| (v.as_str() == Some(id)).then_some(()));
        let name = c.must(o.get("name"), "name", "a text of 1 to 80 characters", text);
        let author = c.may(o.get("author"), "author", "a text of 1 to 80 characters", text);
        let license = c.may(o.get("license"), "license", "a text of 1 to 80 characters", text);
        let kind = c.must(o.get("kind"), "kind", "dark, light", |v| one_of(v, &["dark", "light"]));
        let mut colors = BTreeMap::new();
        if let Some(set) = o.get("colors").and_then(|v| c.object(v, "colors", &COLORS)) {
            for (k, v) in set.iter().filter(|(k, _)| COLORS.contains(&k.as_str())) {
                if let Some(hex) = c.may(Some(v), &format!("colors.{k}"), HEX, color) {
                    colors.insert(k.clone(), hex);
                }
            }
        }
        let background = background(&mut c, o.get("background"));
        let theme = Theme {
            version: 1,
            id: id.into(),
            name: name.unwrap_or_default(),
            author,
            license,
            kind: kind.unwrap_or_default(),
            colors,
            background: background.unwrap_or(Background::None),
            font_family: c.may(o.get("fontFamily"), "fontFamily", "font names separated by commas, at most 200 characters", font),
            font_size: c.number(o.get("fontSize"), "fontSize", (9.0, 24.0)),
            line_height: c.number(o.get("lineHeight"), "lineHeight", (1.0, 2.0)),
            cursor_style: c.one(o.get("cursorStyle"), "cursorStyle", &["block", "bar", "underline"]),
            cursor_blink: c.may(o.get("cursorBlink"), "cursorBlink", "true, false", Value::as_bool),
            padding: c.number(o.get("padding"), "padding", (0.0, 24.0)),
        };
        Some(theme)
    })();
    match theme {
        Some(theme) if c.0.is_empty() => Ok(theme),
        _ => Err(c.0),
    }
}

// ---- pictures ----------------------------------------------------------------------------------

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Png,
    Jpeg,
    Webp,
}

/// What a picture says of itself: its format and its width and height. None: not one of the three, or cut short.
pub fn probe(b: &[u8]) -> Option<(Kind, u32, u32)> {
    let be16 = |i: usize| b.get(i..i + 2).map(|s| u32::from(u16::from_be_bytes([s[0], s[1]])));
    let be32 = |i: usize| b.get(i..i + 4).map(|s| u32::from_be_bytes([s[0], s[1], s[2], s[3]]));
    let le16 = |i: usize| b.get(i..i + 2).map(|s| u32::from(u16::from_le_bytes([s[0], s[1]])));
    let le24 = |i: usize| b.get(i..i + 3).map(|s| u32::from_le_bytes([s[0], s[1], s[2], 0]));
    let le32 = |i: usize| b.get(i..i + 4).map(|s| u32::from_le_bytes([s[0], s[1], s[2], s[3]]));
    let sized = |kind: Kind, w: u32, h: u32| (w > 0 && h > 0).then_some((kind, w, h));
    if b.starts_with(b"\x89PNG\r\n\x1a\n") {
        if b.get(12..16)? != b"IHDR" {
            return None;
        }
        return sized(Kind::Png, be32(16)?, be32(20)?);
    }
    if b.starts_with(b"RIFF") && b.get(8..12)? == b"WEBP" {
        return match b.get(12..16)? {
            b"VP8X" => sized(Kind::Webp, le24(24)? + 1, le24(27)? + 1),
            b"VP8 " => sized(Kind::Webp, le16(26)? & 0x3fff, le16(28)? & 0x3fff),
            b"VP8L" => {
                let bits = le32(21)?;
                sized(Kind::Webp, (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1)
            }
            _ => None,
        };
    }
    if b.starts_with(&[0xff, 0xd8, 0xff]) {
        let mut at = 2;
        loop {
            if *b.get(at)? != 0xff {
                return None;
            }
            let marker = *b.get(at + 1)?;
            match marker {
                0xff => at += 1, // a fill byte
                0x01 | 0xd0..=0xd8 => at += 2, // a marker with no body
                0xd9 | 0xda => return None, // the picture itself, before any size
                0xc0..=0xcf if !matches!(marker, 0xc4 | 0xc8 | 0xcc) => return sized(Kind::Jpeg, be16(at + 7)?, be16(at + 5)?),
                _ => {
                    let len = be16(at + 2)? as usize;
                    if len < 2 {
                        return None;
                    }
                    at += 2 + len;
                }
            }
        }
    }
    None
}

/// Whether a picture has more than one frame: a PNG with an animation chunk, or a WebP whose header says so (a decoder
/// goes by the same bit). A JPEG has one.
fn moves(b: &[u8]) -> bool {
    if b.starts_with(b"RIFF") {
        return b.get(12..16) == Some(b"VP8X") && b.get(20).is_some_and(|flags| flags & 0x02 != 0);
    }
    let mut at = 8;
    while let (true, Some(head)) = (b.starts_with(b"\x89PNG"), b.get(at..at + 8)) {
        if &head[4..] == b"acTL" {
            return true;
        }
        at += 12 + u32::from_be_bytes([head[0], head[1], head[2], head[3]]) as usize;
    }
    false
}

/// The bytes of the file the person picked, when it is a plain file within the limits and a picture.
pub fn read_picked(path: &Path) -> Result<Vec<u8>, String> {
    let file = fs::File::open(path).map_err(|_| UNUSABLE)?;
    let meta = file.metadata().map_err(|_| UNUSABLE)?;
    if !meta.is_file() || meta.len() > MAX_PICK_BYTES {
        return Err(UNUSABLE.into());
    }
    let bytes = read_capped(file, MAX_PICK_BYTES).ok_or(UNUSABLE)?;
    match probe(&bytes) {
        Some((_, w, h)) if u64::from(w) * u64::from(h) <= MAX_PICK_PIXELS => Ok(bytes),
        _ => Err(UNUSABLE.into()),
    }
}

fn read_capped(file: fs::File, max: u64) -> Option<Vec<u8>> {
    let mut bytes = Vec::new();
    file.take(max + 1).read_to_end(&mut bytes).ok()?;
    (bytes.len() as u64 <= max).then_some(bytes)
}

// ---- the folders -------------------------------------------------------------------------------

/// One folder as the page hears of it.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Entry {
    pub id: String,
    /// None: the file is missing or refused, and `problems` says why
    pub theme: Option<Theme>,
    pub problems: Vec<Problem>,
    /// which `theme.json` this is: `save` takes it, and refuses when the file has changed since
    pub stamp: String,
    /// which picture the theme's file is ("" without one): another value, another picture
    pub picture: String,
    /// the last picture the theme used, when it uses none now and the file is still there: Picture goes back to it
    pub spare: Option<String>,
    /// comes with omher (bundled_themes.rs): it has no folder, and a change to it is made in a copy
    pub bundled: bool,
}

pub fn root(home: &Path) -> PathBuf {
    layout::config_dir(home).join("term-themes")
}

pub(crate) fn is_plain_dir(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|m| m.is_dir() && !m.file_type().is_symlink() && !layout::is_reparse_point(&m))
}

/// The folder of theme `id`: a real folder inside a real `~/.omher/term-themes`, no link on the way.
fn folder(home: &Path, id: &str) -> Option<PathBuf> {
    let dir = root(home).join(id);
    (valid_id(id) && is_plain_dir(&layout::config_dir(home)) && is_plain_dir(&root(home)) && is_plain_dir(&dir)).then_some(dir)
}

/// The bytes of the plain file `path`, at most `max`.
pub(crate) fn read_plain(path: &Path, max: u64) -> Option<Vec<u8>> {
    layout::open_regular_no_follow(path).ok().and_then(|f| read_capped(f, max))
}

fn stamp_of(bytes: Option<&[u8]>) -> String {
    bytes.map(|b| Sha256::digest(b).iter().map(|b| format!("{b:02x}")).collect()).unwrap_or_default()
}

#[cfg(test)]
thread_local!(static READS: std::cell::Cell<usize> = const { std::cell::Cell::new(0) });

/// The picture `file` in `dir`, or what is wrong with it.
fn read_picture(dir: &Path, file: &str) -> Result<Vec<u8>, Problem> {
    #[cfg(test)]
    READS.set(READS.get() + 1);
    let refuse = |wrong, accepted: String| Err(Problem { field: "background.file".into(), wrong, accepted });
    let path = dir.join(file);
    match fs::symlink_metadata(&path) {
        Err(_) => return refuse(Wrong::Missing, format!("the picture {file} to the theme's folder")),
        Ok(m) if !m.is_file() || m.file_type().is_symlink() || layout::is_reparse_point(&m) => return refuse(Wrong::Refused, "a file in the theme's folder, not a link".into()),
        Ok(m) if m.len() > MAX_PICTURE_BYTES => return refuse(Wrong::Refused, "a picture of at most 12 MB".into()),
        Ok(_) => {}
    }
    let Some(bytes) = read_plain(&path, MAX_PICTURE_BYTES) else { return refuse(Wrong::Refused, "a file that can be read".into()) };
    match probe(&bytes) {
        Some(_) if moves(&bytes) => refuse(Wrong::Refused, "a still picture, not an animated one".into()),
        Some((_, w, h)) if u64::from(w) * u64::from(h) <= MAX_PICTURE_PIXELS => Ok(bytes),
        Some(_) => refuse(Wrong::Refused, "a picture of at most 40 megapixels".into()),
        None => refuse(Wrong::Refused, "a whole PNG, JPEG or WebP picture".into()),
    }
}

/// What tells one state of a file from another without reading it: its size, its times and which file it is.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
struct Mark {
    len: u64,
    modified: Option<SystemTime>,
    /// Unix: the inode and when it last changed, which nobody can set back. Windows: when the file was made; one put in its
    /// place within 15 s takes that over, so there its size or its age has to differ.
    which: (u64, i64, i64),
}

fn mark(m: &fs::Metadata) -> Mark {
    #[cfg(unix)]
    let which = {
        use std::os::unix::fs::MetadataExt;
        (m.ino(), m.ctime(), m.ctime_nsec())
    };
    #[cfg(windows)]
    let which = {
        use std::os::windows::fs::MetadataExt;
        (m.creation_time(), 0, 0)
    };
    Mark { len: m.len(), modified: m.modified().ok(), which }
}

/// A picture as it was looked at: which one it is, or what is wrong with it.
type Looked = (Mark, Result<String, Problem>);
/// Whether the file was last touched long enough ago for its times to tell of the next change.
fn at_rest(m: &Mark) -> bool {
    let long_ago = |t: SystemTime| t.elapsed().is_ok_and(|d| d > AT_REST);
    #[cfg(unix)]
    let settled = long_ago(SystemTime::UNIX_EPOCH + Duration::new(m.which.1.max(0) as u64, m.which.2 as u32));
    #[cfg(not(unix))]
    let settled = true;
    settled && m.modified.is_some_and(long_ago)
}

/// The pictures looked at so far: a folder that changed says nothing of the other folders' pictures, which are large.
static PICTURES: Mutex<BTreeMap<PathBuf, Looked>> = Mutex::new(BTreeMap::new());
/// A file written a moment ago may change once more within the grain of its times: it is not remembered yet.
const AT_REST: Duration = Duration::from_secs(2);

/// Which picture `file` in `dir` is, or what is wrong with it. Read only when it is not the one looked at last time.
fn picture_stamp(dir: &Path, file: &str) -> Result<String, Problem> {
    let path = dir.join(file);
    let now = || fs::symlink_metadata(&path).ok().map(|m| mark(&m));
    let before = now();
    if let Some((_, known)) = PICTURES.lock().unwrap().get(&path).filter(|(m, _)| Some(m) == before.as_ref()) {
        return known.clone();
    }
    let found = read_picture(dir, file).map(|bytes| stamp_of(Some(&bytes)));
    if let Some(m) = before.filter(|m| Some(m) == now().as_ref() && at_rest(m)) {
        PICTURES.lock().unwrap().insert(path, (m, found.clone()));
    }
    found
}

/// Beside `theme.json`, while the theme uses no picture: the name of the one it used last.
const LAST: &str = ".last-picture";

/// The last picture the theme in `dir` used, when it can still be used.
fn last_picture(dir: &Path) -> Option<String> {
    let name = String::from_utf8(read_plain(&dir.join(LAST), 100)?).ok()?;
    (valid_picture_name(&name) && picture_stamp(dir, &name).is_ok()).then_some(name)
}

/// The theme `id` that comes with omher, unless something of that name is in the person's folders: theirs is used then.
fn bundled(home: &Path, id: &str) -> Option<&'static Bundled> {
    bundled_themes::find(id).filter(|b| fs::symlink_metadata(root(home).join(b.id)).is_err())
}

impl Bundled {
    fn entry(&self) -> Entry {
        let (theme, problems) = match serde_json::from_slice(self.file).map(|v| validate(&v, self.id)) {
            Ok(Ok(theme)) => (Some(theme), Vec::new()),
            Ok(Err(problems)) => (None, problems),
            Err(_) => (None, Vec::new()),
        };
        let picture = self.picture.map(|b| stamp_of(Some(b))).unwrap_or_default();
        Entry { id: self.id.into(), theme, problems, stamp: stamp_of(Some(self.file)), picture, spare: None, bundled: true }
    }
}

/// The theme `id`, checked, its picture too. Nothing holds up a change meanwhile: one that came between the
/// file and its picture is looked at again.
pub fn check(home: &Path, id: &str) -> Entry {
    if let Some(b) = bundled(home, id) {
        return b.entry();
    }
    let mut entry = look_at(home, id);
    for _ in 0..3 {
        let now = || folder(home, id).map(|dir| stamp_of(read_plain(&dir.join("theme.json"), MAX_FILE).as_deref()));
        if entry.problems.is_empty() || now().is_none_or(|stamp| stamp == entry.stamp) {
            break;
        }
        entry = look_at(home, id);
    }
    entry
}

fn look_at(home: &Path, id: &str) -> Entry {
    let mut entry = Entry { id: id.into(), theme: None, problems: Vec::new(), stamp: String::new(), picture: String::new(), spare: None, bundled: false };
    let mut refuse = |field: &str, wrong, accepted: &str| entry.problems.push(Problem { field: field.into(), wrong, accepted: accepted.into() });
    if !valid_id(id) {
        refuse("folder", Wrong::Refused, "a name of a-z, 0-9 and -, at most 64 characters");
        return entry;
    }
    let Some(dir) = folder(home, id) else {
        refuse("folder", Wrong::Refused, "a folder in ~/.omher/term-themes, not a link");
        return entry;
    };
    let path = dir.join("theme.json");
    if fs::symlink_metadata(&path).is_err() {
        refuse("theme.json", Wrong::Missing, "the file theme.json to the theme's folder");
        return entry;
    }
    let Some(bytes) = read_plain(&path, MAX_FILE) else {
        refuse("theme.json", Wrong::Refused, "a file of at most 16 KB, not a link");
        return entry;
    };
    entry.stamp = stamp_of(Some(&bytes));
    let value: Value = match serde_json::from_slice(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&bytes)) {
        Ok(v) => v,
        Err(e) => {
            refuse("theme.json", Wrong::Refused, &format!("valid JSON (line {}, column {})", e.line(), e.column()));
            return entry;
        }
    };
    let theme = match validate(&value, id) {
        Ok(t) => t,
        Err(problems) => {
            entry.problems = problems;
            return entry;
        }
    };
    let used = match &theme.background {
        Background::Image { file, .. } => match picture_stamp(&dir, file) {
            Ok(stamp) => {
                entry.picture = stamp;
                Some(file.clone())
            }
            Err(problem) => {
                entry.problems.push(problem);
                return entry;
            }
        },
        _ => None,
    };
    entry.spare = if used.is_some() { None } else { last_picture(&dir) };
    entry.theme = Some(theme);
    entry
}

fn ids(home: &Path) -> Vec<String> {
    if !is_plain_dir(&layout::config_dir(home)) || !is_plain_dir(&root(home)) {
        return Vec::new();
    }
    let mut out: Vec<String> = fs::read_dir(root(home))
        .into_iter()
        .flatten()
        .flatten()
        .filter(|e| e.file_type().is_ok_and(|t| !t.is_file()))
        .filter_map(|e| e.file_name().into_string().ok())
        .filter(|n| !n.starts_with('.') && n.chars().count() <= 80 && !n.chars().any(hidden))
        .collect();
    out.sort();
    out.truncate(MAX_THEMES);
    out
}

/// Every theme folder, by name, and then the themes that come with omher.
pub fn read_all(home: &Path) -> Vec<Entry> {
    let ours = bundled_themes::ALL.iter().filter_map(|b| bundled(home, b.id)).map(Bundled::entry);
    read_own(home).into_iter().chain(ours).collect()
}

fn read_own(home: &Path) -> Vec<Entry> {
    let all: Vec<Entry> = ids(home).iter().map(|id| check(home, id)).collect();
    PICTURES.lock().unwrap().retain(|path, _| !path.starts_with(root(home)) || path.exists());
    all
}

/// The bytes of theme `id`'s picture.
pub fn picture(home: &Path, id: &str) -> Result<Vec<u8>, String> {
    if let Some(b) = bundled(home, id) {
        return b.picture.map(<[u8]>::to_vec).ok_or(UNAVAILABLE.into());
    }
    match (folder(home, id), check(home, id).theme.map(|t| t.background)) {
        (Some(dir), Some(Background::Image { file, .. })) => read_picture(&dir, &file).map_err(|p| p.to_string()),
        _ => Err(UNAVAILABLE.into()),
    }
}

/// The name of a picture omher puts there: the start of its content's hash, so a file by that name with other content is
/// not omher's.
fn our_name(stamp: &str, digits: usize) -> String {
    format!("background-{}.jpg", &stamp[..digits])
}
const DIGITS: [usize; 3] = [16, 32, 64];

/// A picture omher put there, as it left it. No other file in a theme's folder is ever removed.
fn is_ours(dir: &Path, name: &str) -> bool {
    DIGITS.iter().any(|n| name.len() == our_name(&"0".repeat(64), *n).len())
        && read_plain(&dir.join(name), MAX_PICTURE_BYTES).is_some_and(|b| DIGITS.iter().any(|n| our_name(&stamp_of(Some(&b)), *n) == name))
}

/// Put the page's JPEG in theme `id`'s folder and return its file name. The theme uses it once it is saved with it.
pub fn put_picture(home: &Path, id: &str, bytes: &[u8]) -> Result<String, String> {
    if bytes.len() as u64 > MAX_PICTURE_BYTES || !matches!(probe(bytes), Some((Kind::Jpeg, w, h)) if w.max(h) <= MAX_SIDE) {
        return Err(UNUSABLE.into());
    }
    let dir = folder(home, id).ok_or(UNAVAILABLE)?;
    let stamp = stamp_of(Some(bytes));
    for name in DIGITS.map(|n| our_name(&stamp, n)) {
        let path = dir.join(&name);
        if fs::symlink_metadata(&path).is_err() {
            layout::atomic_write_owner_only(home, &path, bytes).map_err(|_| UNAVAILABLE)?;
            return Ok(name);
        }
        if read_plain(&path, MAX_PICTURE_BYTES).as_deref() == Some(bytes) {
            return Ok(name);
        }
        // someone else's by now: it is not written over
    }
    Err(UNAVAILABLE.into())
}

fn make_dir(path: &Path) -> Result<(), String> {
    fs::create_dir_all(path).map_err(|_| UNAVAILABLE)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o700)).map_err(|_| UNAVAILABLE)?;
    }
    Ok(())
}

/// Write a theme. `base` is the stamp of the file the change was made from: when the file is another one by now, an
/// edit from outside is not written over ([`CHANGED`]). None makes a new theme ([`EXISTS`] when its folder is there).
/// `drop` is a picture the person removed or replaced: it is deleted when omher put it there, and any other file stays.
pub fn save(home: &Path, theme: &Value, base: Option<&str>, drop: Option<&str>) -> Result<Entry, String> {
    let id = theme.get("id").and_then(Value::as_str).filter(|id| valid_id(id)).ok_or(UNAVAILABLE)?;
    let theme = validate(theme, id).map_err(|p| p.first().map(Problem::to_string).unwrap_or_default())?;
    let dir = root(home).join(id);
    let mut was = None;
    match base {
        None => {
            if fs::symlink_metadata(&dir).is_ok() {
                return Err(EXISTS.into());
            }
            let config = layout::config_dir(home);
            if [&config, &root(home)].iter().any(|d| fs::symlink_metadata(d).is_ok() && !is_plain_dir(d)) || ids(home).len() >= MAX_THEMES {
                return Err(UNAVAILABLE.into());
            }
            if !config.exists() {
                make_dir(&config)?;
            }
            make_dir(&root(home))?;
            make_dir(&dir)?;
        }
        Some(base) => {
            folder(home, id).ok_or(UNAVAILABLE)?;
            let bytes = read_plain(&dir.join("theme.json"), MAX_FILE);
            if stamp_of(bytes.as_deref()) != base {
                return Err(CHANGED.into());
            }
            let old = bytes.and_then(|b| serde_json::from_slice::<Value>(&b).ok()).and_then(|v| validate(&v, id).ok());
            if let Some(Theme { background: Background::Image { file, .. }, .. }) = old {
                was = Some(file);
            }
        }
    }
    let used = match &theme.background {
        Background::Image { file, .. } => {
            picture_stamp(&dir, file).map_err(|p| p.to_string())?;
            Some(file.as_str())
        }
        _ => None,
    };
    // before the theme: it says nothing while the theme uses a picture. Something else by that name (a link, a folder)
    // is left alone, and then no picture is offered to go back to
    if let (Some(was), None) = (&was, used) {
        let note = dir.join(LAST);
        if drop != Some(was) {
            let _ = layout::atomic_write_owner_only(home, &note, was.as_bytes());
        } else if fs::symlink_metadata(&note).is_ok_and(|m| m.is_file()) {
            let _ = fs::remove_file(note);
        }
    }
    let body = serde_json::to_string_pretty(&theme).map_err(|e| e.to_string())? + "\n";
    layout::atomic_write_owner_only(home, &dir.join("theme.json"), body.as_bytes()).map_err(|_| UNAVAILABLE)?;
    // the same file under another case, where the disk takes one for the other
    let in_use = |name: &str| used.is_some_and(|u| u.eq_ignore_ascii_case(name));
    if let Some(name) = drop.filter(|n| valid_picture_name(n) && !in_use(n) && is_ours(&dir, n)) {
        let _ = fs::remove_file(dir.join(name));
    }
    Ok(check(home, id))
}

// ---- the watcher -------------------------------------------------------------------------------

/// Every `theme.json` and picture in the theme folders: another value when any of them was touched.
type Seen = Vec<(String, Option<Mark>)>;

fn look(home: &Path) -> Seen {
    let mut seen = Seen::new();
    for id in ids(home) {
        let dir = root(home).join(&id);
        if !is_plain_dir(&dir) {
            seen.push((id, None)); // refused: what is behind a link is not looked at
            continue;
        }
        for e in fs::read_dir(&dir).into_iter().flatten().flatten() {
            let Ok(name) = e.file_name().into_string() else { continue };
            if name.eq_ignore_ascii_case("theme.json") || valid_picture_name(&name) {
                seen.push((format!("{id}/{name}"), e.metadata().ok().map(|m| mark(&m))));
            }
        }
        seen.push((format!("{id}/"), None));
    }
    // which theme is in use, as `omher theme apply` changes it (term_choice.rs)
    let choice = crate::term_choice::path(home);
    seen.push((String::new(), fs::symlink_metadata(choice).ok().map(|m| mark(&m))));
    seen.sort();
    seen
}

/// Tells the page when a theme folder or the choice of one changed, whoever changed it.
pub struct Watcher(Arc<AtomicBool>);

impl Watcher {
    pub fn start(app: AppHandle, home: Option<PathBuf>) -> Watcher {
        let stop = Arc::new(AtomicBool::new(false));
        if let Some(home) = home {
            let stop = Arc::clone(&stop);
            let _ = std::thread::Builder::new().name("omher-term-themes".into()).spawn(move || {
                let mut last = look(&home);
                while !stop.load(Ordering::Relaxed) {
                    std::thread::sleep(POLL_EVERY);
                    let now = look(&home);
                    if now != last {
                        last = now;
                        let _ = app.emit(EVENT, ());
                    }
                }
            });
        }
        Watcher(stop)
    }

    pub fn quit(&self) {
        self.0.store(true, Ordering::Relaxed);
    }
}

// ---- commands ----------------------------------------------------------------------------------

/// One change to the folders at a time. Reading them waits for nobody ([`check`]).
static IO: Mutex<()> = Mutex::new(());

pub(crate) async fn off_main<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn term_themes_read() -> Result<Vec<Entry>, String> {
    off_main(|| Ok(read_all(&crate::user_home()?))).await
}

#[tauri::command]
pub async fn term_theme_save(theme: Value, base: Option<String>, drop: Option<String>) -> Result<Entry, String> {
    off_main(move || {
        let home = crate::user_home()?;
        // a large picture is read before the others have to wait
        if let (Some(id), Some(file)) = (theme["id"].as_str(), theme["background"]["file"].as_str().filter(|f| valid_picture_name(f))) {
            let _ = folder(&home, id).map(|dir| picture_stamp(&dir, file));
        }
        let _io = IO.lock().unwrap();
        save(&home, &theme, base.as_deref(), drop.as_deref())
    })
    .await
}

#[tauri::command]
pub async fn term_theme_picture(id: String) -> Result<tauri::ipc::Response, String> {
    off_main(move || picture(&crate::user_home()?, &id)).await.map(tauri::ipc::Response::new)
}

/// The system's open dialog, for pictures only. No bytes: the person closed it.
#[tauri::command]
pub async fn term_theme_pick_picture(window: tauri::Window, title: String) -> Result<tauri::ipc::Response, String> {
    use tauri_plugin_dialog::DialogExt;
    let dialog = window.dialog().file().set_parent(&window).set_title(title).add_filter("PNG, JPG, WebP", &EXTENSIONS);
    let bytes = off_main(move || match dialog.blocking_pick_file() {
        Some(file) => read_picked(&file.into_path().map_err(|_| UNUSABLE)?),
        None => Ok(Vec::new()),
    })
    .await?;
    Ok(tauri::ipc::Response::new(bytes))
}

/// The body is the JPEG's bytes; the header `theme` names the theme.
#[tauri::command]
pub async fn term_theme_put_picture(request: tauri::ipc::Request<'_>) -> Result<String, String> {
    let tauri::ipc::InvokeBody::Raw(bytes) = request.body() else { return Err(UNUSABLE.into()) };
    let id = request.headers().get("theme").and_then(|v| v.to_str().ok()).unwrap_or("").to_string();
    let bytes = bytes.clone();
    off_main(move || {
        let _io = IO.lock().unwrap();
        put_picture(&crate::user_home()?, &id, &bytes)
    })
    .await
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn home(tag: &str) -> PathBuf {
        let home = std::env::temp_dir().join(format!("omher-term-themes-{tag}-{}", getrandom::u64().unwrap()));
        fs::create_dir(&home).unwrap();
        home
    }

    fn minimal(id: &str) -> Value {
        json!({ "version": 1, "id": id, "name": "Night harbour", "kind": "dark" })
    }
    fn with(mut v: Value, k: &str, to: Value) -> Value {
        v[k] = to;
        v
    }
    /// `theme.json` and other files, written from outside as an agent would.
    fn write(home: &Path, id: &str, name: &str, bytes: &[u8]) -> PathBuf {
        let dir = root(home).join(id);
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join(name), bytes).unwrap();
        dir.join(name)
    }
    /// The picture files in a theme's folder, by name.
    fn pictures_in(dir: &Path) -> Vec<String> {
        let mut names: Vec<String> = fs::read_dir(dir).unwrap().filter_map(|e| e.unwrap().file_name().into_string().ok()).filter(|n| valid_picture_name(n)).collect();
        names.sort();
        names
    }
    fn fields(p: &[Problem]) -> Vec<&str> {
        p.iter().map(|p| p.field.as_str()).collect()
    }

    /// The header of a JPEG `w` by `h`: an APP0 segment, a fill byte, then the frame's size.
    fn jpeg(w: u16, h: u16) -> Vec<u8> {
        let mut b = vec![0xff, 0xd8, 0xff, 0xe0, 0x00, 0x04, 0x4a, 0x46, 0xff, 0xff, 0xc0, 0x00, 0x11, 0x08];
        b.extend(h.to_be_bytes());
        b.extend(w.to_be_bytes());
        b.extend([3, 1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1]);
        b
    }

    fn png(w: u32, h: u32) -> Vec<u8> {
        let mut b = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR".to_vec();
        b.extend(w.to_be_bytes());
        b.extend(h.to_be_bytes());
        b
    }

    fn webp(kind: &[u8; 4], body: &[u8]) -> Vec<u8> {
        let mut b = b"RIFF\0\0\0\0WEBP".to_vec();
        b.extend(kind);
        b.extend([0; 4]);
        b.extend(body);
        b
    }

    #[test]
    fn a_picture_s_own_header_names_its_format_and_size() {
        assert_eq!(probe(&png(640, 480)), Some((Kind::Png, 640, 480)));
        assert_eq!(probe(&jpeg(1920, 1080)), Some((Kind::Jpeg, 1920, 1080)));
        assert_eq!(probe(&webp(b"VP8X", &[0, 0, 0, 0, 0x7f, 0x02, 0, 0xdf, 0x01, 0])), Some((Kind::Webp, 640, 480)));
        assert_eq!(probe(&webp(b"VP8 ", &[0, 0, 0, 0x9d, 0x01, 0x2a, 0x80, 0x02, 0xe0, 0x01])), Some((Kind::Webp, 640, 480)));
        let bits: u32 = 639 | (479 << 14);
        let mut lossless = vec![0x2f];
        lossless.extend(bits.to_le_bytes());
        assert_eq!(probe(&webp(b"VP8L", &lossless)), Some((Kind::Webp, 640, 480)));
        for bad in [&b""[..], b"GIF89a\x01\0\x01\0", b"<svg/>", &png(0, 5), &png(5, 5)[..20], &jpeg(9, 9)[..12], &[0xff, 0xd8, 0xff, 0xda, 0, 4], &[0xff, 0xd8, 0xff, 0xe0, 0, 0, 0]] {
            assert_eq!(probe(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn only_a_picture_within_the_limits_is_read_from_the_dialog() {
        let home = home("pick");
        let at = |name: &str, bytes: &[u8]| {
            let p = home.join(name);
            fs::write(&p, bytes).unwrap();
            p
        };
        assert_eq!(read_picked(&at("a.png", &png(640, 480))).unwrap(), png(640, 480));
        // the name says nothing: the bytes do
        assert!(read_picked(&at("b.png", b"#!/bin/sh")).is_err());
        assert!(read_picked(&at("huge.png", &png(20_000, 20_000))).is_err());
        assert!(read_picked(&home).is_err());
        assert!(read_picked(&home.join("missing.png")).is_err());
        let big = fs::File::create(home.join("big.png")).unwrap();
        big.set_len(MAX_PICK_BYTES + 1).unwrap();
        assert!(read_picked(&home.join("big.png")).is_err());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_theme_needs_four_fields_and_keeps_what_it_says() {
        let t = validate(&minimal("a"), "a").unwrap();
        assert_eq!(t.background, Background::None);
        // a look field left out stays out: the person's own setting holds
        assert_eq!(serde_json::to_value(&t).unwrap(), with(minimal("a"), "background", json!({ "type": "none" })));
        let full = json!({
            "version": 1, "id": "a", "name": "밤 항구", "author": "김 작가", "license": "CC-BY-4.0", "kind": "light",
            "colors": COLORS.iter().map(|k| (k.to_string(), json!("#0a0b0c"))).collect::<Map<_, _>>(),
            "background": { "type": "image", "file": "harbour.webp", "fit": "tile", "soften": "light", "veil": 0.5 },
            "fontFamily": "Fira Code, \"D2Coding\"", "fontSize": 13.5, "lineHeight": 1.3, "cursorStyle": "bar", "cursorBlink": false, "padding": 8.0,
        });
        assert_eq!(serde_json::to_value(validate(&full, "a").unwrap()).unwrap(), full);
        let t = validate(&with(minimal("a"), "background", json!({ "type": "gradient", "from": "#AABBCC", "to": "#000000" })), "a").unwrap();
        assert_eq!(t.background, Background::Gradient { from: "#aabbcc".into(), to: "#000000".into(), angle: 135, veil: 0.8 });
    }

    #[test]
    fn a_refusal_names_the_field_the_problem_and_what_is_accepted() {
        let say = |v: Value| validate(&v, "a").unwrap_err().iter().map(Problem::to_string).collect::<Vec<_>>();
        assert_eq!(say(json!([])), ["theme.json: not accepted; use a JSON object"]);
        assert_eq!(say(with(minimal("a"), "version", json!(2))), ["version: not accepted; use 1"]);
        assert_eq!(say(with(minimal("a"), "id", json!("b"))), ["id: not accepted; use \"a\", the name of its folder"]);
        assert_eq!(say(with(minimal("a"), "background", json!({ "type": "gradient", "from": "#000000", "to": "#000000", "veil": 1 }))), ["background.veil: not accepted; use a number from 0 to 0.95"]);
        assert_eq!(say(with(minimal("a"), "background", json!({ "type": "none", "file": "a.png" }))), ["background.file: not a field here; use type"]);
        assert_eq!(say(with(minimal("a"), "script", json!("x")))[0].split(';').next(), Some("script: not a field here"));
        // every problem at once
        let v = json!({ "version": 1, "id": "a", "kind": "dim", "fontSize": 99, "colors": { "blurple": "#fff", "red": "red" } });
        assert_eq!(fields(&validate(&v, "a").unwrap_err()), ["name", "kind", "colors.blurple", "colors.red", "fontSize"]);
    }

    #[test]
    fn a_theme_is_data_only() {
        for (k, bad) in [
            ("fontFamily", json!("x; } body { background: url(http://x)")),
            ("fontFamily", json!("")),
            ("name", json!("a\u{202e}b")),
            ("name", json!("")),
            ("author", json!("x".repeat(81))),
            ("cursorStyle", json!("beam")),
            ("cursorBlink", json!(1)),
            ("padding", json!(-1)),
            ("lineHeight", json!("1.2")),
            ("colors", json!([])),
            ("background", json!("x.png")),
        ] {
            assert_eq!(fields(&validate(&with(minimal("a"), k, bad.clone()), "a").unwrap_err()), [k], "{bad}");
        }
        let file = |f: Value| validate(&with(minimal("a"), "background", json!({ "type": "image", "file": f })), "a").map_err(|p| fields(&p).join(" "));
        for good in ["a.png", "Harbour_2.final.JPG", "x-1.jpeg", "9.webp"] {
            assert!(file(json!(good)).is_ok(), "{good}");
        }
        for bad in ["../a.png", "a/b.png", "a\\b.png", "/a.png", "C:a.png", ".a.png", "a.svg", "a.png ", "a", "", "https://x.y/a.png", "a.png\0", "a%2fb.png", "NUL.png", "com1.jpg"] {
            assert_eq!(file(json!(bad)).unwrap_err(), "background.file", "{bad}");
        }
        for bad in ["", "A", "a b", "../a", "-a", "nul", &"a".repeat(65)] {
            assert!(!valid_id(bad), "{bad}");
        }
    }

    #[test]
    fn the_folders_are_read_and_a_bad_one_says_why() {
        let home = home("read");
        assert_eq!(read_own(&home), []);
        write(&home, "good", "theme.json", format!("\u{feff}{}", minimal("good")).as_bytes());
        write(&home, "half", "theme.json", b"{\"version\": 1,");
        write(&home, "empty", "notes.txt", b"");
        write(&home, "Bad Name", "theme.json", b"{}");
        write(&home, "big", "theme.json", &vec![b' '; MAX_FILE as usize + 1]);
        fs::write(root(&home).join("README.md"), "not a theme").unwrap();
        let picture = |id: &str, bytes: Option<&[u8]>| {
            write(&home, id, "theme.json", with(minimal(id), "background", json!({ "type": "image", "file": "p.jpg" })).to_string().as_bytes());
            bytes.map(|b| write(&home, id, "p.jpg", b));
        };
        picture("pic", Some(&jpeg(4000, 3000)));
        picture("pic-gone", None);
        picture("pic-half", Some(&jpeg(9, 9)[..12]));
        picture("pic-huge", Some(&jpeg(9000, 9000)));
        let all: Vec<(String, String)> = read_own(&home).iter().map(|e| (e.id.clone(), e.problems.iter().map(Problem::to_string).collect::<Vec<_>>().join("|"))).collect();
        let want = [
            ("Bad Name", "folder: not accepted; use a name of a-z, 0-9 and -, at most 64 characters"),
            ("big", "theme.json: not accepted; use a file of at most 16 KB, not a link"),
            ("empty", "theme.json: missing; add the file theme.json to the theme's folder"),
            ("good", ""),
            ("half", "theme.json: not accepted; use valid JSON (line 1, column 14)"),
            ("pic", ""),
            ("pic-gone", "background.file: missing; add the picture p.jpg to the theme's folder"),
            ("pic-half", "background.file: not accepted; use a whole PNG, JPEG or WebP picture"),
            ("pic-huge", "background.file: not accepted; use a picture of at most 40 megapixels"),
        ];
        assert_eq!(all, want.map(|(a, b)| (a.to_string(), b.to_string())));
        assert_eq!(super::picture(&home, "pic").unwrap(), jpeg(4000, 3000));
        assert!(super::picture(&home, "pic-half").is_err() && super::picture(&home, "good").is_err() && super::picture(&home, "../pic").is_err());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_save_makes_a_theme_changes_it_and_never_writes_over_an_edit_from_outside() {
        let home = home("save");
        let made = save(&home, &minimal("mine"), None, None).unwrap();
        assert_eq!(made.theme.as_ref().unwrap().name, "Night harbour");
        assert_eq!(save(&home, &minimal("mine"), None, None), Err(EXISTS.into()));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = |p: PathBuf| fs::metadata(p).unwrap().permissions().mode() & 0o777;
            assert_eq!([mode(root(&home)), mode(root(&home).join("mine")), mode(root(&home).join("mine/theme.json"))], [0o700, 0o700, 0o600]);
        }
        let next = save(&home, &with(minimal("mine"), "fontSize", json!(15)), Some(&made.stamp), None).unwrap();
        assert_eq!(next.theme.unwrap().font_size, Some(15.0));
        let outside = with(minimal("mine"), "name", json!("By an agent"));
        write(&home, "mine", "theme.json", outside.to_string().as_bytes());
        assert_eq!(save(&home, &minimal("mine"), Some(&next.stamp), None), Err(CHANGED.into()));
        assert_eq!(check(&home, "mine").theme.unwrap().name, "By an agent");
        for bad in [json!({}), minimal("../x"), with(minimal("mine"), "kind", json!("dim")), with(minimal("mine"), "background", json!({ "type": "image", "file": "gone.png" }))] {
            assert!(save(&home, &bad, Some(&check(&home, "mine").stamp), None).is_err(), "{bad}");
        }
        // nothing is left beside the theme, no temporary file either
        assert_eq!(fs::read_dir(layout::config_dir(&home)).unwrap().count(), 1);
        assert_eq!(fs::read_dir(root(&home).join("mine")).unwrap().count(), 1);
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_replaced_or_removed_picture_goes_and_the_person_s_own_files_stay() {
        let home = home("pictures");
        let image = |file: &str| with(minimal("mine"), "background", json!({ "type": "image", "file": file }));
        let e = save(&home, &minimal("mine"), None, None).unwrap();
        write(&home, "mine", "sketch.png", &png(5, 5));
        let a = put_picture(&home, "mine", &jpeg(2560, 100)).unwrap();
        let e = save(&home, &image(&a), Some(&e.stamp), None).unwrap();
        assert!(e.picture.len() == 64 && e.spare.is_none());
        // the same picture again is the same file
        assert_eq!(put_picture(&home, "mine", &jpeg(2560, 100)).unwrap(), a);
        let b = put_picture(&home, "mine", &jpeg(10, 10)).unwrap();
        let next = save(&home, &image(&b), Some(&e.stamp), Some(&a)).unwrap();
        assert_ne!(next.picture, e.picture);
        assert_eq!(pictures_in(&root(&home).join("mine")), [b.as_str(), "sketch.png"]);
        // None keeps the picture to go back to; Remove takes it away
        let none = save(&home, &minimal("mine"), Some(&next.stamp), None).unwrap();
        assert_eq!(none.spare.as_deref(), Some(b.as_str()));
        save(&home, &minimal("mine"), Some(&none.stamp), Some(&b)).unwrap();
        assert_eq!(pictures_in(&root(&home).join("mine")), ["sketch.png"]);
        let heavy = [jpeg(10, 10), vec![0; MAX_PICTURE_BYTES as usize]].concat();
        for bad in [&png(5, 5)[..], &jpeg(2561, 5), b"", &heavy] {
            assert!(put_picture(&home, "mine", bad).is_err());
        }
        assert!(put_picture(&home, "other", &jpeg(5, 5)).is_err());
        fs::remove_dir_all(home).unwrap();
    }

    /// `chunk` with its length before it, as PNG has them (the checksum is not read).
    fn chunk(name: &[u8; 4], body: &[u8]) -> Vec<u8> {
        [&(body.len() as u32).to_be_bytes()[..], name, body, &[0; 4]].concat()
    }

    #[test]
    fn a_picture_that_moves_is_refused_and_says_so() {
        let home = home("moves");
        write(&home, "a", "theme.json", with(minimal("a"), "background", json!({ "type": "image", "file": "p.png" })).to_string().as_bytes());
        let still = [png(64, 64), vec![8, 6, 0, 0, 0, 0, 0, 0, 0], chunk(b"IDAT", b"acTL"), chunk(b"IEND", b"")].concat();
        let apng = [png(64, 64), vec![8, 6, 0, 0, 0, 0, 0, 0, 0], chunk(b"gAMA", &[0; 4]), chunk(b"acTL", &[0; 8]), chunk(b"IDAT", b"x")].concat();
        let vp8x = |flags: u8| webp(b"VP8X", &[flags, 0, 0, 0, 0x7f, 0x02, 0, 0xdf, 0x01, 0]);
        let mut say = |bytes: &[u8]| {
            write(&home, "a", "p.png", bytes);
            check(&home, "a").problems.iter().map(Problem::to_string).collect::<Vec<_>>().join("|")
        };
        assert_eq!([say(&still), say(&vp8x(0x10))], ["", ""]);
        let refused = "background.file: not accepted; use a still picture, not an animated one";
        assert_eq!([say(&apng), say(&vp8x(0x12))], [refused, refused]);
        assert!(super::picture(&home, "a").is_err());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_save_deletes_only_the_picture_it_drops_and_only_one_omher_wrote() {
        let home = home("drops");
        let dir = root(&home).join("mine");
        let image = |file: &str| with(minimal("mine"), "background", json!({ "type": "image", "file": file }));
        save(&home, &minimal("mine"), None, None).unwrap();
        let go = |theme: &Value, drop: Option<&str>| save(&home, theme, Some(&check(&home, "mine").stamp), drop).unwrap();
        // two placed by hand, one of them under a name like omher's own
        let by_hand = ["harbour.jpg", "background-0123456789abcdef.jpg"];
        for name in by_hand {
            write(&home, "mine", name, &jpeg(5, 5));
            go(&image(name), None);
            let e = go(&minimal("mine"), Some(name)); // Remove
            assert!(e.problems.is_empty() && dir.join(name).exists(), "{name}");
        }
        go(&image("harbour.jpg"), None);
        let a = put_picture(&home, "mine", &jpeg(6, 6)).unwrap();
        let e = go(&image(&a), Some("harbour.jpg")); // Replace
        assert!(e.problems.is_empty() && e.theme.is_some());
        // a change that was waiting when the next picture was put there is written first: that picture stays
        let b = put_picture(&home, "mine", &jpeg(7, 7)).unwrap();
        go(&image(&a), None);
        assert!(dir.join(&b).exists());
        go(&image(&b), Some(&a));
        assert!(!dir.join(&a).exists() && dir.join(&b).exists());
        // omher's own, changed by someone since: theirs now
        fs::write(dir.join(&b), jpeg(8, 8)).unwrap();
        go(&minimal("mine"), Some(&b));
        assert!(dir.join(&b).exists());
        assert_eq!(pictures_in(&dir).len(), 3);
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn the_picture_to_go_back_to_is_the_last_one_in_use_or_none() {
        let home = home("spare");
        let dir = root(&home).join("mine");
        let image = |file: &str| with(minimal("mine"), "background", json!({ "type": "image", "file": file }));
        let gradient = with(minimal("mine"), "background", json!({ "type": "gradient", "from": "#000000", "to": "#ffffff" }));
        save(&home, &minimal("mine"), None, None).unwrap();
        let go = |theme: &Value, drop: Option<&str>| save(&home, theme, Some(&check(&home, "mine").stamp), drop).unwrap().spare;
        write(&home, "mine", "a-old.jpg", &jpeg(5, 5));
        write(&home, "mine", "z-last.jpg", &jpeg(6, 6));
        // a picture nobody used is not offered
        assert_eq!(check(&home, "mine").spare, None);
        assert_eq!(go(&image("a-old.jpg"), None), None);
        assert_eq!(go(&image("z-last.jpg"), None), None);
        assert_eq!(go(&minimal("mine"), None).as_deref(), Some("z-last.jpg"));
        assert_eq!(go(&gradient, None).as_deref(), Some("z-last.jpg")); // still, one more change on
        fs::remove_file(dir.join("z-last.jpg")).unwrap();
        assert_eq!(check(&home, "mine").spare, None); // gone, and no other in its place
        // removed by the person: not offered, though a file placed by hand stays on the disk
        go(&image("a-old.jpg"), None);
        assert_eq!(go(&minimal("mine"), Some("a-old.jpg")), None);
        assert!(dir.join("a-old.jpg").exists());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_note_of_the_last_picture_that_cannot_be_written_holds_up_no_save() {
        let home = home("note");
        let image = with(minimal("a"), "background", json!({"type": "image", "file": "p.jpg"}));
        let none = with(minimal("a"), "background", json!({"type": "none"}));
        write(&home, "a", "theme.json", image.to_string().as_bytes());
        write(&home, "a", "p.jpg", &jpeg(5, 5));
        let note = root(&home).join("a").join(LAST);
        let mine = home.join("mine");
        fs::write(&mine, "mine").unwrap();
        for case in if cfg!(unix) { &["folder", "link"][..] } else { &["folder"][..] } {
            if *case == "folder" {
                fs::create_dir(&note).unwrap();
            } else {
                #[cfg(unix)]
                std::os::unix::fs::symlink(&mine, &note).unwrap();
            }
            let e = save(&home, &image, Some(&check(&home, "a").stamp), None).unwrap();
            let e = save(&home, &none, Some(&e.stamp), None).unwrap_or_else(|why| panic!("{case}: {why}"));
            assert_eq!((e.problems.len(), e.spare), (0, None), "{case}");
            // removed in Settings: the note goes, what is not one stays
            let e = save(&home, &image, Some(&check(&home, "a").stamp), None).unwrap();
            save(&home, &none, Some(&e.stamp), Some("p.jpg")).unwrap();
            assert_eq!(fs::read_to_string(&mine).unwrap(), "mine");
            if *case == "folder" {
                fs::remove_dir(&note).unwrap();
            } else {
                #[cfg(unix)]
                assert!(fs::symlink_metadata(&note).unwrap().file_type().is_symlink());
            }
        }
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_last_picture_that_cannot_be_used_now_is_not_offered() {
        let home = home("spare-bad");
        write(&home, "a", "theme.json", minimal("a").to_string().as_bytes());
        write(&home, "a", "p.jpg", &jpeg(5, 5));
        fs::write(root(&home).join("a").join(LAST), "p.jpg").unwrap();
        assert_eq!(check(&home, "a").spare.as_deref(), Some("p.jpg"));
        for bad in [&b"not a picture"[..], &jpeg(9000, 9000)] {
            write(&home, "a", "p.jpg", bad);
            assert_eq!(check(&home, "a").spare, None);
        }
        fs::remove_dir_all(home).unwrap();
    }

    /// macOS and Windows find a file whatever the case of its name.
    #[cfg(any(target_os = "macos", windows))]
    #[test]
    fn the_picture_in_use_stays_whatever_the_case_of_its_name() {
        let home = home("case");
        let e = save(&home, &minimal("mine"), None, None).unwrap();
        let name = put_picture(&home, "mine", &jpeg(5, 5)).unwrap();
        let image = with(minimal("mine"), "background", json!({ "type": "image", "file": name.to_uppercase() }));
        let e = save(&home, &image, Some(&e.stamp), None).unwrap();
        assert!(e.problems.is_empty(), "{:?}", e.problems);
        let e = save(&home, &image, Some(&e.stamp), Some(&name)).unwrap();
        assert!(e.problems.is_empty() && root(&home).join("mine").join(&name).exists());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn the_folders_are_read_while_a_change_is_being_written() {
        let _io = IO.lock().unwrap_or_else(|e| e.into_inner());
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || tx.send(tauri::async_runtime::block_on(term_themes_read()).is_ok()));
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)), Ok(true));
    }

    #[test]
    fn the_watcher_sees_the_theme_among_many_files_and_nothing_behind_a_link() {
        let home = home("watch-many");
        for i in 0..100 {
            write(&home, "a", &format!("note-{i}.txt"), b"x");
            write(&home, "a", &format!("p-{i}.jpg"), b"x");
        }
        write(&home, "a", "theme.json", b"{}");
        let names = |home: &Path| look(home).into_iter().map(|s| s.0).collect::<Vec<_>>();
        let seen = names(&home);
        assert!(seen.contains(&"a/theme.json".to_string()) && (0..100).all(|i| seen.contains(&format!("a/p-{i}.jpg"))), "{seen:?}");
        #[cfg(unix)]
        {
            let other = home.join("private");
            fs::create_dir(&other).unwrap();
            fs::write(other.join("theme.json"), "{}").unwrap();
            std::os::unix::fs::symlink(&other, root(&home).join("b")).unwrap();
            let seen = names(&home);
            assert!(seen.contains(&"b".to_string()) && !seen.iter().any(|n| n.starts_with("b/")), "{seen:?}");
        }
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_picture_is_read_again_only_when_it_is_another_one() {
        let home = home("cache");
        let old = SystemTime::now() - Duration::from_secs(60);
        let age = |id: &str, at: SystemTime| fs::File::options().write(true).open(root(&home).join(id).join("p.jpg")).unwrap().set_modified(at).unwrap();
        for id in ["a", "b"] {
            write(&home, id, "theme.json", with(minimal(id), "background", json!({ "type": "image", "file": "p.jpg" })).to_string().as_bytes());
            write(&home, id, "p.jpg", &jpeg(5, 5));
        }
        let read = || {
            READS.set(0);
            let all = read_own(&home);
            (READS.get(), all.into_iter().map(|e| e.picture).collect::<Vec<_>>())
        };
        // one that was just written may change once more under the same times: it is not remembered yet
        assert_eq!((read().0, read().0), (2, 2));
        for id in ["a", "b"] {
            age(id, old);
        }
        // nor is one whose age was set back a moment ago (Windows does not tell)
        #[cfg(unix)]
        assert_eq!((read().0, read().0), (2, 2));
        std::thread::sleep(AT_REST + Duration::from_millis(200));
        let (_, first) = read();
        assert_eq!(read(), (0, first.clone()));
        // another one of the same size in its place; on Windows it takes over when the first was made, so its age differs
        fs::remove_file(root(&home).join("a/p.jpg")).unwrap();
        write(&home, "a", "p.jpg", &jpeg(6, 6));
        age("a", if cfg!(windows) { old + Duration::from_secs(1) } else { old });
        let (n, next) = read();
        assert!(n == 1 && next[0] != first[0] && next[1] == first[1], "{n} {first:?} {next:?}");
        fs::remove_dir_all(&home).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_link_is_never_followed() {
        use std::os::unix::fs::symlink;
        let home = home("link");
        let image = with(minimal("a"), "background", json!({ "type": "image", "file": "p.jpg" }));
        write(&home, "a", "theme.json", image.to_string().as_bytes());
        let outside = home.join("outside.jpg");
        fs::write(&outside, jpeg(5, 5)).unwrap();
        symlink(&outside, root(&home).join("a/p.jpg")).unwrap();
        assert_eq!(check(&home, "a").problems[0].to_string(), "background.file: not accepted; use a file in the theme's folder, not a link");
        let json = home.join("outside.json");
        fs::write(&json, minimal("b").to_string()).unwrap();
        fs::create_dir(root(&home).join("b")).unwrap();
        symlink(&json, root(&home).join("b/theme.json")).unwrap();
        assert_eq!(fields(&check(&home, "b").problems), ["theme.json"]);
        assert!(save(&home, &minimal("b"), Some(""), None).is_err());
        symlink(root(&home).join("a"), root(&home).join("c")).unwrap();
        assert_eq!(check(&home, "c").problems[0].to_string(), "folder: not accepted; use a folder in ~/.omher/term-themes, not a link");
        assert!(save(&home, &minimal("c"), None, None).is_err() && put_picture(&home, "c", &jpeg(5, 5)).is_err());
        assert_eq!(fs::read_to_string(&json).unwrap(), minimal("b").to_string());
        // the whole folder a link: nothing is read or made through it
        let moved = home.join("moved");
        fs::rename(root(&home), &moved).unwrap();
        symlink(&moved, root(&home)).unwrap();
        assert_eq!(read_own(&home), []);
        assert!(save(&home, &minimal("new"), None, None).is_err() && !moved.join("new").exists());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn any_change_in_the_folders_is_seen() {
        let home = home("watch");
        let mut last = look(&home);
        let mut changed = || {
            let now = look(&home);
            let was = std::mem::replace(&mut last, now.clone());
            was != now
        };
        assert!(!changed());
        write(&home, "a", "theme.json", minimal("a").to_string().as_bytes());
        assert!(changed() && !changed());
        write(&home, "a", "p.jpg", &jpeg(5, 5));
        assert!(changed());
        // the same size, written in place
        std::thread::sleep(Duration::from_millis(20));
        write(&home, "a", "p.jpg", &jpeg(6, 6));
        assert!(changed());
        fs::remove_dir_all(root(&home).join("a")).unwrap();
        assert!(changed() && !changed());
        fs::write(crate::term_choice::path(&home), "{}").unwrap();
        assert!(changed() && !changed());
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn what_comes_with_omher_is_what_its_folder_holds() {
        let themes = Path::new(env!("CARGO_MANIFEST_DIR")).join("themes");
        let mut folders: Vec<String> = fs::read_dir(&themes).unwrap().map(|e| e.unwrap()).filter(|e| e.path().is_dir()).map(|e| e.file_name().into_string().unwrap()).filter(|n| valid_id(n)).collect();
        folders.sort();
        assert_eq!(bundled_themes::ALL.iter().map(|b| b.id).collect::<Vec<_>>(), folders);
        let home = home("bundled");
        for b in &bundled_themes::ALL {
            let e = check(&home, b.id);
            assert!(e.bundled && e.problems.is_empty(), "{e:?}");
            let theme = e.theme.unwrap();
            // the person's own font, size and cursor hold under each of them, and no copy is needed to change those
            let look = Theme { name: theme.name.clone(), author: theme.author.clone(), license: theme.license.clone(), colors: theme.colors.clone(), background: theme.background.clone(), ..validate(&minimal(b.id), b.id).unwrap() };
            assert_eq!(theme, Theme { kind: theme.kind.clone(), ..look });
            let Background::Image { file, .. } = &theme.background else {
                assert!(b.picture.is_none() && super::picture(&home, b.id).is_err());
                continue;
            };
            assert_eq!(super::picture(&home, b.id).unwrap(), fs::read(themes.join(b.id).join(file)).unwrap());
            // a copy of it can be made: its picture is one the page may hand back
            assert!(matches!(probe(b.picture.unwrap()), Some((Kind::Jpeg, w, h)) if w.max(h) <= MAX_SIDE));
        }
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn a_person_s_own_theme_is_used_before_one_of_the_same_name_that_comes_with_omher() {
        let home = home("own");
        let ember = |home: &Path| read_all(home).into_iter().filter(|e| e.id == "ember").map(|e| (e.bundled, e.theme.map(|t| t.name))).collect::<Vec<_>>();
        assert_eq!(ember(&home), [(true, Some("Ember".to_string()))]);
        // it is not written to: there is no folder of it, and none is made
        let was = check(&home, "ember");
        assert_eq!(save(&home, &minimal("ember"), Some(&was.stamp), None), Err(UNAVAILABLE.into()));
        assert_eq!(put_picture(&home, "ember", &jpeg(9, 9)), Err(UNAVAILABLE.into()));
        assert!(!root(&home).exists());
        let file = write(&home, "ember", "theme.json", minimal("ember").to_string().as_bytes());
        assert_eq!(ember(&home), [(false, Some("Night harbour".to_string()))]);
        // also one that is not valid now: another look than the person's is not put in its place
        fs::write(&file, "{").unwrap();
        assert_eq!(ember(&home), [(false, None)]);
        write(&home, "moonlit-ridge", "theme.json", minimal("moonlit-ridge").to_string().as_bytes());
        assert!(super::picture(&home, "moonlit-ridge").is_err() && super::picture(&home, "paper-hills").is_ok());
        fs::remove_dir_all(root(&home).join("ember")).unwrap();
        assert_eq!(ember(&home), [(true, Some("Ember".to_string()))]);
        fs::remove_dir_all(home).unwrap();
    }
}
