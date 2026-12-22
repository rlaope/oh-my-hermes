//! Read-only media preview for local terminal paths (images, animated GIFs, and videos).
//!
//! Enforces the same local-only boundary checks as `file_links`: the terminal's foreground
//! process tree must not reach another computer (`file_links::reaches_elsewhere`), the path
//! must resolve to a regular non-executable file on a local volume inside a trusted folder,
//! its extension must be on the media allow-list [`MEDIA_SPECS`], its size must not exceed
//! [`MAX_MEDIA_BYTES`], and its leading bytes must match the format's magic header so
//! non-media files cannot be read by extension spoofing.
use std::fs::OpenOptions;
use std::io::Read;
use std::path::Path;
use std::time::UNIX_EPOCH;

use serde::Serialize;

use crate::file_links;
use crate::sessions::Sessions;

/// Largest local media file read for an in-terminal preview or viewer (50 MiB).
pub const MAX_MEDIA_BYTES: u64 = 50 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum MediaKind {
    Image,
    Gif,
    Video,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MediaSpec {
    pub ext: &'static str,
    pub mime: &'static str,
    pub kind: MediaKind,
}

/// Strictly allow-listed passive media formats (no SVG/HTML/scripts).
pub const MEDIA_SPECS: &[MediaSpec] = &[
    MediaSpec { ext: "png", mime: "image/png", kind: MediaKind::Image },
    MediaSpec { ext: "jpg", mime: "image/jpeg", kind: MediaKind::Image },
    MediaSpec { ext: "jpeg", mime: "image/jpeg", kind: MediaKind::Image },
    MediaSpec { ext: "webp", mime: "image/webp", kind: MediaKind::Image },
    MediaSpec { ext: "bmp", mime: "image/bmp", kind: MediaKind::Image },
    MediaSpec { ext: "avif", mime: "image/avif", kind: MediaKind::Image },
    MediaSpec { ext: "gif", mime: "image/gif", kind: MediaKind::Gif },
    MediaSpec { ext: "mp4", mime: "video/mp4", kind: MediaKind::Video },
    MediaSpec { ext: "m4v", mime: "video/mp4", kind: MediaKind::Video },
    MediaSpec { ext: "webm", mime: "video/webm", kind: MediaKind::Video },
    MediaSpec { ext: "mov", mime: "video/quicktime", kind: MediaKind::Video },
];

#[derive(Debug, Clone, Serialize)]
pub struct MediaHeader {
    pub name: String,
    pub kind: MediaKind,
    pub mime: &'static str,
    pub size: u64,
    pub mtime_ms: u64,
}

/// Look up an allow-listed media spec by file name. Dotfiles and unknown extensions return None.
pub fn media_spec(name: &str, windows: bool) -> Option<MediaSpec> {
    let trimmed = if windows { name.trim_end_matches(['.', ' ']) } else { name };
    let low = trimmed.to_ascii_lowercase();
    let (stem, ext) = low.rsplit_once('.')?;
    if stem.is_empty() {
        return None;
    }
    MEDIA_SPECS.iter().copied().find(|s| s.ext == ext)
}

/// Verify that `bytes` starts with the expected container/image magic header for `ext`.
pub fn matches_magic(ext: &str, bytes: &[u8]) -> bool {
    match ext {
        "png" => bytes.len() >= 8 && &bytes[..8] == b"\x89PNG\r\n\x1a\n",
        "jpg" | "jpeg" => bytes.len() >= 3 && bytes[0] == 0xFF && bytes[1] == 0xD8 && bytes[2] == 0xFF,
        "gif" => bytes.len() >= 6 && (&bytes[..6] == b"GIF87a" || &bytes[..6] == b"GIF89a"),
        "webp" => bytes.len() >= 12 && &bytes[..4] == b"RIFF" && &bytes[8..12] == b"WEBP",
        "bmp" => bytes.len() >= 2 && &bytes[..2] == b"BM",
        "mp4" | "m4v" | "mov" | "avif" => bytes.len() >= 12 && &bytes[4..8] == b"ftyp",
        "webm" => bytes.len() >= 4 && bytes[..4] == [0x1A, 0x45, 0xDF, 0xA3],
        _ => false,
    }
}

/// Pack `[4-byte big-endian header len][UTF-8 JSON header][raw media bytes]` for a single binary IPC reply.
pub fn pack_response(header: &MediaHeader, bytes: &[u8]) -> Result<Vec<u8>, String> {
    let json = serde_json::to_vec(header).map_err(|e| e.to_string())?;
    let len = u32::try_from(json.len()).map_err(|_| "media header too large".to_string())?;
    let mut out = Vec::with_capacity(4 + json.len() + bytes.len());
    out.extend_from_slice(&len.to_be_bytes());
    out.extend_from_slice(&json);
    out.extend_from_slice(bytes);
    Ok(out)
}

fn open_nofollow_nonblock(path: &Path) -> std::io::Result<std::fs::File> {
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    opts.open(path)
}

/// Verify and read one local media file at `path` directly into a single framed IPC buffer
/// (no second 50 MiB copy). Opens with `O_NOFOLLOW | O_NONBLOCK` and re-verifies `fstat` on the open fd.
pub(crate) fn read_local_packed(path: &Path, phone: bool) -> Result<(MediaHeader, Vec<u8>), String> {
    let real = std::fs::canonicalize(path).map_err(|_| "media file not found".to_string())?;
    if phone && real != path {
        return Err("media path changed".into());
    }
    if file_links::local_volume(&real) != Some(true) {
        return Err("not on a local volume".into());
    }
    let in_bundle = real.components().any(|c| c.as_os_str().to_string_lossy().to_ascii_lowercase().ends_with(".app"));
    if in_bundle {
        return Err("refused inside application bundle".into());
    }
    let name = real.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let spec = media_spec(&name, cfg!(windows)).ok_or_else(|| "unsupported media type".to_string())?;

    let file = open_nofollow_nonblock(&real).map_err(|_| "could not open media file".to_string())?;
    let meta = file.metadata().map_err(|_| "media file not found".to_string())?;
    if !meta.is_file() || (phone && !crate::file_download::same_open_file(&file, &real, &meta)) {
        return Err("not a stable regular file".into());
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        if meta.permissions().mode() & 0o111 != 0 {
            return Err("executable file refused".into());
        }
        let (me, my_gid) = unsafe { (libc::getuid(), libc::getgid()) };
        let folder = real.parent().and_then(|p| std::fs::metadata(p).ok());
        let safe = folder.is_some_and(|f| {
            file_links::trusted(
                meta.uid(),
                file_links::Folder { uid: f.uid(), gid: f.gid(), mode: f.mode() },
                me,
                my_gid,
                || file_links::private_group(f.gid(), me),
            )
        });
        if !safe {
            return Err("untrusted folder or owner".into());
        }
    }
    if meta.len() == 0 || meta.len() > MAX_MEDIA_BYTES {
        return Err("media file size out of bounds".into());
    }
    let mtime_ms = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0);
    let mut header = MediaHeader { name, kind: spec.kind, mime: spec.mime, size: meta.len(), mtime_ms };
    let header_json = serde_json::to_vec(&header).map_err(|e| e.to_string())?;
    let hlen = u32::try_from(header_json.len()).map_err(|_| "media header too large".to_string())?;
    let body_offset = 4 + header_json.len();
    let mut out = Vec::with_capacity(body_offset + meta.len().min(MAX_MEDIA_BYTES) as usize);
    out.extend_from_slice(&hlen.to_be_bytes());
    out.extend_from_slice(&header_json);

    let read_n = (&file)
        .take(MAX_MEDIA_BYTES + 1)
        .read_to_end(&mut out)
        .map_err(|_| "could not read media file".to_string())? as u64;
    if read_n == 0 || read_n > MAX_MEDIA_BYTES || (phone && !crate::file_download::same_open_file(&file, &real, &meta)) {
        return Err("media file size out of bounds".into());
    }
    if !matches_magic(spec.ext, &out[body_offset..]) {
        return Err("file content does not match media type".into());
    }
    if read_n != header.size {
        header.size = read_n;
        let body = out.split_off(body_offset);
        return Ok((header.clone(), pack_response(&header, &body)?));
    }
    Ok((header, out))
}

/// Read local media path `text` referenced by terminal session `id` (with shell folder `cwd`).
/// Refuses any terminal whose foreground tree reaches another computer, container, or multiplexer.
pub fn read_for_terminal(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Result<Vec<u8>, String> {
    read_for_terminal_mode(sessions, id, text, cwd, crate::remote_web::is_headless())
}

pub fn read_for_terminal_mode(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>, phone: bool) -> Result<Vec<u8>, String> {
    let programs = sessions.front_programs(id).ok_or_else(|| "terminal session unavailable".to_string())?;
    if file_links::reaches_elsewhere(&programs) {
        return Err("remote terminal media refused".into());
    }
    let home = crate::user_home().ok();
    let resolve = || if phone {
        file_links::phone_path(sessions, id, text, cwd, home.as_deref())
    } else {
        file_links::resolve(text, cwd, home.as_deref(), cfg!(windows))
    };
    let path = resolve().ok_or_else(|| "invalid media path".to_string())?;
    let (_, packed) = read_local_packed(&path, phone)?;
    if phone && (resolve().as_ref() != Some(&path) || sessions.front_programs(id).is_none_or(|p| file_links::reaches_elsewhere(&p))) {
        return Err("terminal or file changed during preview".into());
    }
    Ok(packed)
}

#[cfg(test)]
mod tests {
    use super::*;

    const PNG_1X1: &[u8] = &[
        0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
    ];
    const GIF_HDR: &[u8] = b"GIF89a\x01\x00\x01\x00\x00\x00\x00;";
    const MP4_HDR: &[u8] = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42";
    const WEBM_HDR: &[u8] = &[0x1A, 0x45, 0xDF, 0xA3, 0x9F, 0x42, 0x86, 0x81];

    #[test]
    fn allow_list_accepts_media_and_refuses_scripts_and_svg() {
        assert_eq!(media_spec("hero.PNG", false).map(|s| s.kind), Some(MediaKind::Image));
        assert_eq!(media_spec("loop.gif", false).map(|s| s.kind), Some(MediaKind::Gif));
        assert_eq!(media_spec("demo.mp4", false).map(|s| s.kind), Some(MediaKind::Video));
        assert_eq!(media_spec("clip.mov", false).map(|s| s.mime), Some("video/quicktime"));
        assert_eq!(media_spec("clip.webm", false).map(|s| s.mime), Some("video/webm"));
        for bad in ["a.svg", "a.html", "a.js", ".png", "README", "secrets.env", "run.sh"] {
            assert_eq!(media_spec(bad, false), None, "{bad}");
        }
    }

    #[test]
    fn magic_header_blocks_disguised_files() {
        assert!(matches_magic("png", PNG_1X1));
        assert!(matches_magic("gif", GIF_HDR));
        assert!(matches_magic("mp4", MP4_HDR));
        assert!(matches_magic("webm", WEBM_HDR));
        assert!(!matches_magic("png", b"API_KEY=supersecret\n"));
        assert!(!matches_magic("gif", PNG_1X1));
        assert!(!matches_magic("mp4", b"<html><script>alert(1)</script></html>"));
    }

    #[test]
    fn reads_valid_local_media_and_packs_framed_response() {
        let dir = std::env::temp_dir().join(format!("omher-term-media-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        }
        let png = dir.join("shot.png");
        let gif = dir.join("anim.gif");
        let mp4 = dir.join("clip.mp4");
        let fake = dir.join("fake.png");
        std::fs::write(&png, PNG_1X1).unwrap();
        std::fs::write(&gif, GIF_HDR).unwrap();
        std::fs::write(&mp4, MP4_HDR).unwrap();
        std::fs::write(&fake, b"SECRET=1234").unwrap();

        let (h_png, packed) = read_local_packed(&png, false).unwrap();
        assert_eq!(h_png.kind, MediaKind::Image);
        assert_eq!(h_png.mime, "image/png");
        let hlen = u32::from_be_bytes([packed[0], packed[1], packed[2], packed[3]]) as usize;
        assert_eq!(&packed[4 + hlen..], PNG_1X1);

        assert_eq!(read_local_packed(&gif, false).unwrap().0.kind, MediaKind::Gif);
        assert_eq!(read_local_packed(&mp4, false).unwrap().0.kind, MediaKind::Video);
        assert!(read_local_packed(&fake, false).is_err(), "disguised text must be refused");
        assert!(read_local_packed(&dir, false).is_err(), "directory must be refused");

        let _ = std::fs::remove_dir_all(&dir);
    }
}
