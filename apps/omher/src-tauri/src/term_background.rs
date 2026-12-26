//! Settings › Terminal › Background: the picture behind the terminals (rule 120). The person picks a file in the
//! system's own dialog, which this module opens, so the page never names a path. The page draws the picked picture
//! again at most 2560 px wide or high and hands back a JPEG; that copy, never the picked file, is kept as
//! `~/.omher/term-backgrounds/<id>.jpg` (folder 0700, file 0600 on Unix). The id is made here, 32 hex digits, and is
//! all the page's settings hold. Both the picked bytes and the copy are checked by their own header (a real PNG, JPEG
//! or WebP, and its size in pixels) before anything decodes or keeps them.
use crate::layout;
use std::fs;
use std::io::{ErrorKind, Read};
use std::path::{Path, PathBuf};

/// The largest file taken from the dialog.
pub const MAX_PICK_BYTES: u64 = 40 * 1024 * 1024;
/// The most pixels a picked picture may have: the page decodes it at 4 bytes a pixel.
pub const MAX_PICK_PIXELS: u64 = 80_000_000;
/// A kept copy: its longest side and its size.
pub const MAX_SIDE: u32 = 2560;
pub const MAX_COPY_BYTES: u64 = 12 * 1024 * 1024;
/// What the dialog lists.
pub const EXTENSIONS: [&str; 4] = ["png", "jpg", "jpeg", "webp"];

/// What the page is told when the picked file cannot be used; it has its own words for it.
const UNUSABLE: &str = "not a usable picture";
const UNAVAILABLE: &str = "background picture unavailable";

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

fn valid_id(id: &str) -> bool {
    id.len() == 32 && id.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn dir(home: &Path) -> PathBuf {
    layout::config_dir(home).join("term-backgrounds")
}

/// `<id>.jpg`, with neither the folder nor `~/.omher` nor the file itself a link. A missing one is fine here.
fn target(home: &Path, id: &str) -> Result<PathBuf, String> {
    if !valid_id(id) {
        return Err(UNAVAILABLE.into());
    }
    let dir = dir(home);
    match fs::symlink_metadata(&dir) {
        Ok(m) if !m.is_dir() || m.file_type().is_symlink() || layout::is_reparse_point(&m) => return Err(UNAVAILABLE.into()),
        Err(e) if e.kind() != ErrorKind::NotFound => return Err(UNAVAILABLE.into()),
        _ => {}
    }
    let path = dir.join(format!("{id}.jpg"));
    layout::ensure_safe_target(home, &path).map_err(|_| UNAVAILABLE)?;
    Ok(path)
}

fn is_copy(bytes: &[u8]) -> bool {
    bytes.len() as u64 <= MAX_COPY_BYTES && matches!(probe(bytes), Some((Kind::Jpeg, w, h)) if w.max(h) <= MAX_SIDE)
}

/// Keep the page's JPEG and return the id it is kept under.
pub fn save(home: &Path, bytes: &[u8]) -> Result<String, String> {
    if !is_copy(bytes) {
        return Err(UNUSABLE.into());
    }
    let mut raw = [0u8; 16];
    getrandom::fill(&mut raw).map_err(|_| UNAVAILABLE)?;
    let id: String = raw.iter().map(|b| format!("{b:02x}")).collect();
    let path = target(home, &id)?;
    let dir = dir(home);
    fs::create_dir_all(&dir).map_err(|_| UNAVAILABLE)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).map_err(|_| UNAVAILABLE)?;
    }
    layout::atomic_write_owner_only(home, &path, bytes).map_err(|_| UNAVAILABLE)?;
    Ok(id)
}

/// A kept copy. An error for one that is missing or no longer a copy this module would keep.
pub fn read(home: &Path, id: &str) -> Result<Vec<u8>, String> {
    let path = target(home, id)?;
    let file = layout::open_regular_no_follow(&path).map_err(|_| UNAVAILABLE)?;
    let bytes = read_capped(file, MAX_COPY_BYTES).ok_or(UNAVAILABLE)?;
    if is_copy(&bytes) {
        Ok(bytes)
    } else {
        Err(UNAVAILABLE.into())
    }
}

/// Take a kept copy away. One that is already gone is done.
pub fn remove(home: &Path, id: &str) -> Result<(), String> {
    match fs::remove_file(target(home, id)?) {
        Err(e) if e.kind() != ErrorKind::NotFound => Err(UNAVAILABLE.into()),
        _ => Ok(()),
    }
}

async fn off_main<T: Send + 'static>(f: impl FnOnce() -> Result<T, String> + Send + 'static) -> Result<T, String> {
    tauri::async_runtime::spawn_blocking(f).await.map_err(|e| e.to_string())?
}

/// The system's open dialog, for pictures only. No bytes: the person closed it.
#[tauri::command]
pub async fn term_background_pick(window: tauri::Window, title: String) -> Result<tauri::ipc::Response, String> {
    use tauri_plugin_dialog::DialogExt;
    let dialog = window.dialog().file().set_parent(&window).set_title(title).add_filter("PNG, JPG, WebP", &EXTENSIONS);
    let bytes = off_main(move || match dialog.blocking_pick_file() {
        Some(file) => read_picked(&file.into_path().map_err(|_| UNUSABLE)?),
        None => Ok(Vec::new()),
    })
    .await?;
    Ok(tauri::ipc::Response::new(bytes))
}

/// The body is the JPEG's bytes.
#[tauri::command]
pub async fn term_background_save(request: tauri::ipc::Request<'_>) -> Result<String, String> {
    let tauri::ipc::InvokeBody::Raw(bytes) = request.body() else { return Err(UNUSABLE.into()) };
    let bytes = bytes.clone();
    let home = crate::user_home()?;
    off_main(move || save(&home, &bytes)).await
}

#[tauri::command]
pub async fn term_background_read(id: String) -> Result<tauri::ipc::Response, String> {
    let home = crate::user_home()?;
    off_main(move || read(&home, &id)).await.map(tauri::ipc::Response::new)
}

#[tauri::command]
pub async fn term_background_remove(id: String) -> Result<(), String> {
    let home = crate::user_home()?;
    off_main(move || remove(&home, &id)).await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn home(tag: &str) -> PathBuf {
        let home = std::env::temp_dir().join(format!("omher-term-bg-{tag}-{}", getrandom::u64().unwrap()));
        fs::create_dir(&home).unwrap();
        home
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
    fn a_copy_is_kept_under_its_own_id_and_read_back_and_removed_twice() {
        let home = home("keep");
        let a = save(&home, &jpeg(2560, 100)).unwrap();
        let b = save(&home, &jpeg(10, 10)).unwrap();
        assert!(valid_id(&a) && a != b);
        assert_eq!(read(&home, &a).unwrap(), jpeg(2560, 100));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = |p: PathBuf| fs::metadata(p).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode(dir(&home)), 0o700);
            assert_eq!(mode(dir(&home).join(format!("{a}.jpg"))), 0o600);
        }
        remove(&home, &a).unwrap();
        remove(&home, &a).unwrap();
        assert!(read(&home, &a).is_err());
        assert_eq!(read(&home, &b).unwrap(), jpeg(10, 10));
        // nothing else is left beside it, no temporary file either
        assert_eq!(fs::read_dir(dir(&home)).unwrap().count(), 1);
        assert_eq!(fs::read_dir(layout::config_dir(&home)).unwrap().count(), 1);
        fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn what_is_not_a_copy_is_neither_kept_nor_read() {
        let home = home("refuse");
        assert!(save(&home, &png(10, 10)).is_err());
        assert!(save(&home, &jpeg(2561, 10)).is_err());
        assert!(save(&home, b"").is_err());
        let mut heavy = jpeg(10, 10);
        heavy.resize(MAX_COPY_BYTES as usize + 1, 0);
        assert!(save(&home, &heavy).is_err());
        assert!(!layout::config_dir(&home).exists());
        for id in ["", "../../etc/passwd", "ABCDEF0123456789ABCDEF0123456789", "0123456789abcdef0123456789abcdef.jpg"] {
            assert!(read(&home, id).is_err() && remove(&home, id).is_err(), "{id}");
        }
        // a copy damaged on disk
        let id = save(&home, &jpeg(10, 10)).unwrap();
        fs::write(dir(&home).join(format!("{id}.jpg")), b"no longer a picture").unwrap();
        assert!(read(&home, &id).is_err());
        fs::remove_dir_all(home).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_link_is_never_followed() {
        use std::os::unix::fs::symlink;
        let home = home("link");
        let id = save(&home, &jpeg(10, 10)).unwrap();
        let file = dir(&home).join(format!("{id}.jpg"));
        let outside = home.join("outside.jpg");
        fs::rename(&file, &outside).unwrap();
        symlink(&outside, &file).unwrap();
        assert!(read(&home, &id).is_err() && remove(&home, &id).is_err());
        assert!(outside.exists());
        let real = home.join("real");
        fs::rename(dir(&home), &real).unwrap();
        symlink(&real, dir(&home)).unwrap();
        assert!(save(&home, &jpeg(10, 10)).is_err());
        assert_eq!(fs::read_dir(&real).unwrap().count(), 1);
        fs::remove_dir_all(home).unwrap();
    }
}
