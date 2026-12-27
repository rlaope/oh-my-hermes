//! File downloads: remote web terminal file reads (BOUNDARY rules 60 and 88) and desktop Save-dialog
//! writes (BOUNDARY rule 87).
//!
//! Kept outside `file_links.rs` so `file_links.rs` remains metadata-only. Reads bytes only when
//! remote web mode is active (`remote_web::is_on`), only for paths approved by
//! `file_links::resolve_openable`, opened without following symlinks (`O_NOFOLLOW` on Unix), and
//! bounded to [`MAX_BYTES`]. Desktop saves write only to a path the person picked in the system
//! Save dialog, bounded to [`MAX_BYTES`], refusing symlinks (`O_NOFOLLOW` on Unix) and directories.
use std::fs::OpenOptions;
use std::io::{Read, Write};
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

/// Write downloaded attachment bytes to a destination the person picked in the system Save dialog,
/// bounded to [`MAX_BYTES`] and refusing symlinks (`O_NOFOLLOW` on Unix) and directories.
pub fn save_bytes_to_path(path: &Path, data: &[u8]) -> Result<(), String> {
    if data.is_empty() {
        return Err("file is empty".into());
    }
    if (data.len() as u64) > MAX_BYTES {
        return Err(format!("file is larger than {} MiB", MAX_BYTES / (1024 * 1024)));
    }
    let existed = match path.symlink_metadata() {
        Ok(meta) => {
            if meta.file_type().is_symlink() {
                return Err("refusing to write through a symlink".into());
            }
            if meta.is_dir() {
                return Err("cannot overwrite a folder".into());
            }
            if !meta.is_file() {
                return Err("not a regular file".into());
            }
            true
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => false,
        Err(e) => return Err(format!("cannot inspect save destination: {e}")),
    };
    let mut opts = OpenOptions::new();
    opts.write(true).create(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(libc::O_NOFOLLOW);
    }
    let mut file = opts.open(path).map_err(|e| format!("cannot open save destination: {e}"))?;
    let meta = file.metadata().map_err(|e| format!("cannot stat save destination: {e}"))?;
    if !meta.is_file() {
        return Err("not a regular file".into());
    }
    if let Err(e) = file
        .set_len(0)
        .and_then(|()| file.write_all(data))
        .and_then(|()| file.flush())
    {
        drop(file);
        if !existed {
            let _ = std::fs::remove_file(path);
        }
        return Err(format!("cannot write file: {e}"));
    }
    Ok(())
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

    #[test]
    fn saves_bytes_to_new_and_existing_regular_file() {
        let dir = tmp_dir("save-regular");
        let dest = dir.join("report.pdf");
        save_bytes_to_path(&dest, b"first version").expect("new file saves");
        assert_eq!(fs::read(&dest).unwrap(), b"first version");

        save_bytes_to_path(&dest, b"second").expect("existing regular file overwrites cleanly");
        assert_eq!(fs::read(&dest).unwrap(), b"second");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn refuses_empty_and_oversize_save_payloads() {
        let dir = tmp_dir("save-bounds");
        let dest = dir.join("out.bin");

        let empty_err = save_bytes_to_path(&dest, b"").expect_err("empty payload refused");
        assert!(empty_err.contains("empty"), "err: {empty_err}");
        assert!(!dest.exists());

        let huge = vec![0u8; (MAX_BYTES as usize) + 1];
        let big_err = save_bytes_to_path(&dest, &huge).expect_err("oversize payload refused");
        assert!(big_err.contains("25") || big_err.contains("large"), "err: {big_err}");
        assert!(!dest.exists());
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn refuses_saving_to_directory_or_symlink() {
        let dir = tmp_dir("save-refuse");
        let err = save_bytes_to_path(&dir, b"hello").expect_err("directory refused");
        assert!(err.contains("folder"), "err: {err}");

        #[cfg(unix)]
        {
            let target = dir.join("target.txt");
            fs::write(&target, b"keep").unwrap();
            let link = dir.join("alias.txt");
            std::os::unix::fs::symlink(&target, &link).unwrap();
            let link_err = save_bytes_to_path(&link, b"overwrite").expect_err("symlink refused");
            assert!(link_err.contains("symlink"), "err: {link_err}");
            assert_eq!(fs::read(&target).unwrap(), b"keep");
        }
        let _ = fs::remove_dir_all(&dir);
    }
}
