//! Remote web mode file download for a terminal file link (BOUNDARY rules 60 and 88).
//!
//! Kept outside `file_links.rs` so `file_links.rs` remains metadata-only. Reads bytes only when
//! remote web mode is active (`remote_web::is_on`), only for paths approved by
//! `file_links::resolve_openable`, opened without following symlinks (`O_NOFOLLOW` on Unix), and
//! bounded to [`MAX_BYTES`].
use std::fs::OpenOptions;
use std::io::Read;
use std::path::Path;

use serde::Serialize;

use crate::sessions::Sessions;

pub const MAX_BYTES: u64 = 25 * 1024 * 1024;

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct DownloadedFile {
    pub name: String,
    pub data_base64: String,
}

/// Bind the transfer to the checked path and the same open file throughout the read.
pub(crate) fn same_open_file(file: &std::fs::File, path: &Path, before: &std::fs::Metadata) -> bool {
    let (Ok(now), Ok(named)) = (file.metadata(), path.symlink_metadata()) else { return false };
    if !named.is_file() || path.canonicalize().ok().as_deref() != Some(path) {
        return false;
    }
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        if std::fs::read_link(format!("/proc/self/fd/{}", file.as_raw_fd())).ok().as_deref() != Some(path) {
            return false;
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let identity = |m: &std::fs::Metadata| (m.dev(), m.ino(), m.ctime(), m.ctime_nsec(), m.mode(), m.uid());
        if identity(before) != identity(&now) || identity(&now) != identity(&named) {
            return false;
        }
    }
    [now, named].iter().all(|m| before.len() == m.len() && before.modified().ok() == m.modified().ok())
}

/// Read an already-resolved regular file on disk without following symlinks, capped at [`MAX_BYTES`].
pub fn read_regular_file(path: &Path) -> Result<DownloadedFile, String> {
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    let file = opts.open(path).map_err(|e| format!("cannot open file: {e}"))?;
    let meta = file.metadata().map_err(|e| format!("cannot stat file: {e}"))?;
    if !meta.is_file() {
        return Err("not a regular file".into());
    }
    if meta.len() > MAX_BYTES {
        return Err(format!("file is larger than {} MiB", MAX_BYTES / (1024 * 1024)));
    }
    if !same_open_file(&file, path, &meta) { return Err("file path changed".into()); }
    let mut buf = Vec::with_capacity(meta.len().min(MAX_BYTES) as usize);
    (&file).take(MAX_BYTES + 1)
        .read_to_end(&mut buf)
        .map_err(|e| format!("cannot read file: {e}"))?;
    if (buf.len() as u64) > MAX_BYTES {
        return Err(format!("file is larger than {} MiB", MAX_BYTES / (1024 * 1024)));
    }
    if buf.len() as u64 != meta.len() || !same_open_file(&file, path, &meta) {
        return Err("file changed during download".into());
    }
    let name = path
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| "download".into());
    Ok(DownloadedFile {
        name,
        data_base64: crate::session_files::base64(&buf),
    })
}

/// Read a file path printed in terminal session `id`, allowed only in remote web mode and only
/// when `file_links::resolve_openable` approves the path.
pub fn read_link(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Result<DownloadedFile, String> {
    if !crate::remote_web::is_on() {
        return Err("terminal file download is only available in remote web mode".into());
    }
    static DOWNLOAD: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _transfer = DOWNLOAD.try_lock().map_err(|_| "a terminal download is already running".to_string())?;
    let real = crate::file_links::resolve_openable(sessions, id, text, cwd)
        .ok_or_else(|| "not an openable file link".to_string())?;
    let result = read_regular_file(&real)?;
    if crate::file_links::resolve_openable(sessions, id, text, cwd).as_deref() != Some(&real) {
        return Err("terminal or file changed during download".into());
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn tmp_dir(name: &str) -> std::path::PathBuf {
        let p = std::env::temp_dir().join(format!("omher-file-download-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&p);
        fs::create_dir_all(&p).unwrap();
        p.canonicalize().unwrap()
    }

    #[test]
    fn reads_a_regular_file_as_base64_and_refuses_symlinks_and_dirs() {
        let dir = tmp_dir("regular");
        let file = dir.join("notes.txt");
        fs::write(&file, b"hello omher\n").unwrap();

        let got = read_regular_file(&file).expect("regular file reads");
        assert_eq!(got.name, "notes.txt");
        assert_eq!(got.data_base64, "aGVsbG8gb21oZXIK");

        assert!(read_regular_file(&dir).is_err(), "a directory is refused");

        #[cfg(unix)]
        {
            let link = dir.join("alias.txt");
            std::os::unix::fs::symlink(&file, &link).unwrap();
            assert!(read_regular_file(&link).is_err(), "symlinks are refused with O_NOFOLLOW");
        }
        let _ = fs::remove_dir_all(&dir);
    }

    #[cfg(unix)]
    #[test]
    fn download_cannot_follow_a_replaced_parent_folder() {
        let home = tmp_dir("replaced");
        let archive = home.join("archive");
        fs::create_dir(&archive).unwrap();
        fs::write(archive.join("report.txt"), b"retired").unwrap();
        std::os::unix::fs::symlink(&archive, home.join("current")).unwrap();
        assert!(read_regular_file(&home.join("current/report.txt")).is_err());
    }

    #[test]
    fn refuses_files_larger_than_max_bytes() {
        let dir = tmp_dir("oversize");
        let big = dir.join("big.log");
        let f = fs::File::create(&big).unwrap();
        f.set_len(MAX_BYTES + 1).unwrap();
        drop(f);

        let err = read_regular_file(&big).expect_err("files over 25 MiB must be refused");
        assert!(err.contains("25") || err.contains("large") || err.contains("big"), "err: {err}");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn refuses_read_link_outside_remote_web_mode() {
        let sessions = Sessions::new();
        let err = read_link(&sessions, 1, "/tmp/notes.txt", None).expect_err("desktop mode must refuse");
        assert!(err.contains("remote web"), "err: {err}");
    }
}
