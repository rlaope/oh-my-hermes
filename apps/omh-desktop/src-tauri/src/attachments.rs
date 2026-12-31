//! Only the native picker, an actual OS drop, or an explicit image paste
//! can grant a path. An IPC array of strings is never itself authority.
use serde_json::Value;
use std::{
    collections::HashMap,
    fs::{self, OpenOptions},
    io::{Read, Write},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicU64, Ordering},
        Mutex,
    },
    time::{SystemTime, UNIX_EPOCH},
};
use tauri::{ipc, DragDropEvent, Manager, State, Window, WindowEvent};

static SEQUENCE: AtomicU64 = AtomicU64::new(0);
const MAX_FILE: u64 = 20 * 1024 * 1024;
const MAX_TOTAL: u64 = 2 * MAX_FILE;
const MAX_FILES: usize = 12;
const RESELECT: &str = "The attachment changed or was not selected. Remove it and choose it again.";

#[derive(Clone, PartialEq, Eq)]
struct Fingerprint {
    path: PathBuf,
    modified: SystemTime,
    length: u64,
    #[cfg(unix)]
    identity: (u64, u64),
}

fn fingerprint(path: &Path) -> Option<Fingerprint> {
    let meta = fs::symlink_metadata(path).ok()?;
    if !path.is_absolute() || !meta.is_file() {
        return None;
    }
    stamp(path.canonicalize().ok()?, &meta)
}

fn stamp(path: PathBuf, meta: &fs::Metadata) -> Option<Fingerprint> {
    #[cfg(unix)]
    use std::os::unix::fs::MetadataExt;
    Some(Fingerprint {
        path,
        modified: meta.modified().ok()?,
        length: meta.len(),
        #[cfg(unix)]
        identity: (meta.dev(), meta.ino()),
    })
}

fn plain_parents(path: &Path) -> bool {
    path.ancestors().skip(1).all(|dir| {
        // Finder and std::env::temp_dir can use these system aliases.
        #[cfg(target_os = "macos")]
        if dir == Path::new("/var") || dir == Path::new("/tmp") {
            return true;
        }
        fs::symlink_metadata(dir).is_ok_and(|m| {
            #[cfg(windows)]
            {
                use std::os::windows::fs::MetadataExt;
                if m.file_attributes() & 0x0400 != 0 {
                    return false; // FILE_ATTRIBUTE_REPARSE_POINT
                }
            }
            m.is_dir()
        })
    })
}

fn image_header(path: &Path, bytes: &[u8]) -> bool {
    let Some(ext) = path.extension().and_then(|s| s.to_str()) else {
        return false;
    };
    match ext.to_ascii_lowercase().as_str() {
        "png" => bytes.starts_with(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"),
        "jpg" | "jpeg" => bytes.starts_with(b"\xff\xd8\xff"),
        "gif" => bytes.starts_with(b"GIF87a") || bytes.starts_with(b"GIF89a"),
        "webp" => bytes.starts_with(b"RIFF") && bytes.get(8..12) == Some(b"WEBP"),
        _ => false,
    }
}

#[derive(Default)]
struct Grants {
    paths: HashMap<String, Fingerprint>,
    // Only files created here may ever be deleted.
    pastes: HashMap<String, Fingerprint>,
    profile: Option<String>,
    temp: Option<PathBuf>,
    number: usize,
}

fn open_preview_file(path: &Path) -> std::io::Result<fs::File> {
    let mut opts = OpenOptions::new();
    opts.read(true);
    #[cfg(target_os = "macos")]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(0x0100 | 0x0004); // O_NOFOLLOW | O_NONBLOCK
    }
    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(0o400000 | 0o4000); // O_NOFOLLOW | O_NONBLOCK
    }
    #[cfg(all(target_os = "linux", target_arch = "aarch64"))]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.custom_flags(0o100000 | 0o4000); // O_NOFOLLOW | O_NONBLOCK
    }
    opts.open(path)
}

// A user can replace a temporary path, then select that replacement.
// Its current grant must never become proof that Desktop created the file.
fn remove_paste(name: String, original: Fingerprint) {
    if fingerprint(Path::new(&name)) == Some(original) {
        let _ = fs::remove_file(name);
    }
}

impl Grants {
    fn discard(self) {
        for (name, original) in self.pastes {
            remove_paste(name, original);
        }
        if let Some(dir) = self.temp {
            let _ = fs::remove_dir(dir);
        }
    }
}

#[derive(Default)]
pub struct Selections(Mutex<Grants>);

impl Selections {
    fn grant(&self, name: &str) -> Result<Fingerprint, &'static str> {
        self.0
            .lock()
            .map_err(|_| RESELECT)?
            .paths
            .get(name)
            .cloned()
            .ok_or(RESELECT)
    }

    // Check the open descriptor as well as the name. Release the grants lock
    // during disk I/O, then verify that the selection is still current.
    fn preview(&self, name: &str) -> Result<Vec<u8>, &'static str> {
        let granted = self.grant(name)?;
        let path = Path::new(name);
        if !(1..=MAX_FILE).contains(&granted.length)
            || !plain_parents(path)
            || fingerprint(path).as_ref() != Some(&granted)
        {
            return Err(RESELECT);
        }
        let file = open_preview_file(&granted.path).map_err(|_| RESELECT)?;
        let check = |file: &fs::File| {
            file.metadata().is_ok_and(|m| {
                m.is_file() && stamp(granted.path.clone(), &m).as_ref() == Some(&granted)
            })
        };
        if !check(&file) {
            return Err(RESELECT);
        }
        let mut bytes = Vec::with_capacity(granted.length as usize + 1);
        (&file)
            .take(granted.length + 1)
            .read_to_end(&mut bytes)
            .map_err(|_| RESELECT)?;
        if bytes.len() as u64 != granted.length
            || !check(&file)
            || fingerprint(path).as_ref() != Some(&granted)
            || self.grant(name)? != granted
        {
            return Err(RESELECT);
        }
        if !image_header(path, &bytes) {
            return Err("Preview requires a PNG, JPEG, GIF or WebP image.");
        }
        Ok(bytes)
    }

    pub fn remember(&self, paths: &[String]) {
        let Ok(mut state) = self.0.lock() else { return };
        for name in paths.iter().take(MAX_FILES) {
            if let Some(file) = fingerprint(Path::new(name)) {
                state.paths.insert(name.clone(), file);
            }
        }
    }

    pub fn authorize(&self, request: &Value) -> Result<(), String> {
        if request["method"] == "connect" || request["method"] == "offline" {
            let params = &request["params"];
            let profile = params["profile"].as_str().filter(|p| !p.trim().is_empty());
            let online = request["method"] == "connect";
            let mut state = self.0.lock().map_err(|_| RESELECT)?;
            // Recovery verifies the profile home before reconnecting. A fresh
            // connection (even by the same name) must start with no grants.
            let resume = online
                && params["recovering"] == true
                && profile.is_some()
                && state.profile.as_deref() == profile;
            if !resume {
                let old = std::mem::take(&mut *state);
                if online {
                    state.profile = profile.map(str::to_owned);
                }
                drop(state);
                old.discard();
            }
        }
        let Some(files) = request["params"].get("attachments") else {
            return Ok(());
        };
        let files = files.as_array().ok_or(RESELECT)?;
        if request["method"] != "prompt.submit" || files.len() > MAX_FILES {
            return Err("Attach up to 12 files to a regular message.".into());
        }
        if files.is_empty() {
            return Ok(());
        }
        // A slow volume must not hold the grants mutex. Revalidate the whole
        // batch together in case a selection was released during a stat.
        let mut checked = Vec::with_capacity(files.len());
        let mut total = 0;
        for file in files {
            let name = file.as_str().ok_or(RESELECT)?;
            let granted = self.grant(name)?;
            if fingerprint(Path::new(name)).as_ref() != Some(&granted) {
                return Err(RESELECT.into());
            }
            if granted.length > MAX_FILE {
                return Err("An attachment exceeds 20 MiB.".into());
            }
            total += granted.length;
            if total > MAX_TOTAL {
                return Err("The attachments exceed 40 MiB combined.".into());
            }
            checked.push((name, granted));
        }
        let state = self.0.lock().map_err(|_| RESELECT)?;
        for (name, granted) in checked {
            if state.paths.get(name) != Some(&granted) {
                return Err(RESELECT.into());
            }
        }
        Ok(())
    }

    pub fn cleanup(&self) {
        if let Ok(mut state) = self.0.lock() {
            let old = std::mem::take(&mut *state);
            drop(state);
            old.discard();
        }
    }

    fn paste(&self, png: &[u8]) -> Result<String, String> {
        if png.len() as u64 > MAX_FILE {
            return Err("The pasted image exceeds 20 MiB.".into());
        }
        if png.len() < 45
            || !png.starts_with(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR")
            || !png.ends_with(b"IEND\xaeB\x60\x82")
        {
            return Err("Paste a PNG image.".into());
        }
        let error = "Could not store this image. Try attaching the file instead.";
        let mut state = self.0.lock().map_err(|_| error)?;
        if state.pastes.len() >= MAX_FILES
            || state.pastes.values().map(|f| f.length).sum::<u64>() + png.len() as u64 > MAX_TOTAL
        {
            return Err("Remove some pasted images before adding another.".into());
        }
        if state.temp.is_none() {
            let nonce = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map_err(|_| error)?
                .as_nanos();
            let sequence = SEQUENCE.fetch_add(1, Ordering::Relaxed);
            let dir = std::env::temp_dir().join(format!(
                "omh-desktop-{}-{nonce:x}-{sequence:x}",
                std::process::id()
            ));
            let mut builder = fs::DirBuilder::new();
            builder.recursive(false);
            #[cfg(unix)]
            {
                use std::os::unix::fs::DirBuilderExt;
                builder.mode(0o700);
            }
            builder.create(&dir).map_err(|_| error)?;
            state.temp = Some(dir);
        }
        state.number += 1;
        let path = state
            .temp
            .as_ref()
            .ok_or(error)?
            .join(format!("Pasted-{}.png", state.number));
        let name = path.to_str().ok_or(error)?.to_owned();
        let mut options = OpenOptions::new();
        options.write(true).create_new(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let mut file = options.open(&path).map_err(|_| error)?;
        let result = file.write_all(png);
        drop(file);
        let Some(stamp) = result.ok().and_then(|_| fingerprint(&path)) else {
            let _ = fs::remove_file(path);
            return Err(error.into());
        };
        state.paths.insert(name.clone(), stamp.clone());
        state.pastes.insert(name.clone(), stamp);
        Ok(name)
    }

    fn release(&self, paths: Vec<String>) {
        if let Ok(mut state) = self.0.lock() {
            let mut discarded = Vec::new();
            for name in paths {
                state.paths.remove(&name);
                if let Some(original) = state.pastes.remove(&name) {
                    discarded.push((name, original));
                }
            }
            drop(state);
            for (name, original) in discarded {
                remove_paste(name, original);
            }
        }
    }
}

pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if let WindowEvent::DragDrop(DragDropEvent::Drop { paths, .. }) = event {
        let names: Vec<_> = paths
            .iter()
            .take(MAX_FILES)
            .filter_map(|p| p.to_str().map(str::to_owned))
            .collect();
        window.state::<Selections>().remember(&names);
    }
}

#[tauri::command]
pub async fn selection_preview(
    app: tauri::AppHandle,
    path: String,
) -> Result<ipc::Response, &'static str> {
    tauri::async_runtime::spawn_blocking(move || app.state::<Selections>().preview(&path))
        .await
        .map_err(|_| RESELECT)?
        .map(ipc::Response::new)
}

#[tauri::command]
pub async fn paste_png(
    app: tauri::AppHandle,
    request: ipc::Request<'_>,
) -> Result<String, String> {
    let png = match request.body() {
        ipc::InvokeBody::Raw(bytes) => {
            if bytes.len() as u64 > MAX_FILE {
                return Err("The pasted image exceeds 20 MiB.".into());
            }
            bytes.clone()
        }
        _ => return Err("Paste a PNG image.".into()),
    };
    tauri::async_runtime::spawn_blocking(move || app.state::<Selections>().paste(&png))
        .await
        .map_err(|_| "Could not store this image. Try attaching the file instead.".to_string())?
}

#[tauri::command]
pub fn release_selection(paths: Vec<String>, state: State<'_, Selections>) {
    state.release(paths);
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    const PNG: &[u8] = include_bytes!("../icons/32x32.png");

    fn submission(path: &str) -> Value {
        json!({"method":"prompt.submit","params":{"attachments":[path]}})
    }

    #[test]
    fn picker_only_grants_the_unchanged_selection_and_never_deletes_it() {
        let files = Selections::default();
        let clipboard = files.paste(PNG).unwrap();
        let document = Path::new(&clipboard).with_file_name("Document.txt");
        fs::write(&document, "first").unwrap();
        let name = document.to_str().unwrap().to_owned();
        let req = submission(&name);
        assert!(files.authorize(&req).is_err());
        files.remember(std::slice::from_ref(&name));
        assert!(files.authorize(&req).is_ok());
        fs::write(&document, "different file").unwrap();
        assert!(files.authorize(&req).is_err());
        files.release(vec![name]);
        assert!(document.is_file());
        fs::remove_file(document).unwrap();
        files.cleanup();
    }

    #[test]
    fn only_png_pastes_are_accepted_and_released_on_remove_or_switch() {
        let files = Selections::default();
        assert!(files.paste(b"arbitrary file").is_err());
        let first = files.paste(PNG).unwrap();
        let second = files.paste(PNG).unwrap();
        assert!(files.authorize(&submission(&first)).is_ok());
        assert!(files
            .authorize(&json!({"method":"file.attach","params":{"attachments":[first]}}))
            .is_err());
        files.release(vec![first.clone()]);
        assert!(!Path::new(&first).exists());
        assert!(files.authorize(&submission(&first)).is_err());
        assert!(Path::new(&second).exists());
        files.authorize(&json!({"method":"connect","params":{"profile":"default"}})).unwrap();
        assert!(!Path::new(&second).exists());
    }

    #[test]
    fn reconnect_keeps_draft_grants_only_for_the_current_profile() {
        let files = Selections::default();
        let connect = |profile: &str, recovering: bool| {
            files.authorize(&json!({"method":"connect","params":{"profile":profile,"recovering":recovering}})).unwrap();
        };
        connect("work", false);
        let paste = files.paste(PNG).unwrap();
        let document = Path::new(&paste).with_file_name("Report.txt");
        fs::write(&document, "keep this document").unwrap();
        let name = document.to_str().unwrap().to_owned();
        files.remember(std::slice::from_ref(&name));
        connect("work", true);
        assert_eq!(files.preview(&paste).unwrap(), PNG);
        assert!(files.authorize(&submission(&name)).is_ok());
        fs::write(&document, "new document").unwrap();
        assert!(files.authorize(&submission(&name)).is_err());
        connect("other", true);
        assert!(files.authorize(&submission(&name)).is_err());
        assert!(!Path::new(&paste).exists());
        assert_eq!(fs::read_to_string(&document).unwrap(), "new document");
        fs::remove_file(&document).unwrap();
        fs::remove_dir(document.parent().unwrap()).unwrap();

        for request in [
            json!({"method":"connect","params":{"profile":"work"}}),
            json!({"method":"connect","params":{"recovering":true}}),
            json!({"method":"connect","params":{"profile":"","recovering":true}}),
            json!({"method":"offline","params":{"profile":"work"}}),
        ] {
            connect("work", false);
            let paste = files.paste(PNG).unwrap();
            files.authorize(&request).unwrap();
            assert!(!Path::new(&paste).exists());
        }
    }

    #[test]
    fn cleanup_does_not_remove_replacements_at_former_paste_paths() {
        for release in [true, false] {
            let files = Selections::default();
            let paste = files.paste(PNG).unwrap();
            fs::remove_file(&paste).unwrap();
            fs::write(&paste, "replacement").unwrap();
            files.remember(std::slice::from_ref(&paste));
            if release {
                files.release(vec![paste.clone()]);
            }
            files.cleanup();
            assert_eq!(fs::read_to_string(&paste).unwrap(), "replacement");
            fs::remove_file(&paste).unwrap();
            fs::remove_dir(Path::new(&paste).parent().unwrap()).unwrap();
        }
    }

    #[test]
    fn previews_require_an_unchanged_live_grant() {
        let files = Selections::default();
        let pasted = files.paste(PNG).unwrap();
        assert_eq!(files.preview(&pasted).unwrap(), PNG);
        let photo = Path::new(&pasted).with_file_name("사진 1.PNG");
        let name = photo.to_str().unwrap().to_owned();
        fs::write(&photo, PNG).unwrap();
        assert!(files.preview(&name).is_err());
        files.remember(std::slice::from_ref(&name));
        assert_eq!(files.preview(&name).unwrap(), PNG);
        fs::write(&photo, [PNG, b"new bytes"].concat()).unwrap();
        assert!(files.preview(&name).is_err());
        files.remember(std::slice::from_ref(&name));
        files.release(vec![name.clone()]);
        assert!(files.preview(&name).is_err());
        assert!(photo.exists());
        fs::remove_file(photo).unwrap();
        files.cleanup();
        assert!(files.preview(&pasted).is_err());
    }

    #[test]
    fn previews_reject_documents_mismatches_and_oversize_files() {
        let files = Selections::default();
        let pasted = files.paste(PNG).unwrap();
        for (file, bytes) in [
            ("file.txt", PNG),
            ("wrong.jpg", PNG),
            ("wrong.webp", b"RIFF....WAVE" as &[u8]),
            ("file.gif", b"<svg></svg>"),
            ("truncated.png", b"\x89PNG\r\n\x1a\n"),
        ] {
            let photo = Path::new(&pasted).with_file_name(file);
            fs::write(&photo, bytes).unwrap();
            let name = photo.to_str().unwrap().to_owned();
            files.remember(std::slice::from_ref(&name));
            assert!(files.preview(&name).is_err(), "{file}");
            fs::remove_file(photo).unwrap();
        }
        OpenOptions::new()
            .write(true)
            .open(&pasted)
            .unwrap()
            .set_len(MAX_FILE + 1)
            .unwrap();
        files.remember(std::slice::from_ref(&pasted));
        assert!(files.preview(&pasted).is_err());
        files.cleanup();
        // The test changed the paste. Its owner must now remove it.
        fs::remove_file(&pasted).unwrap();
        fs::remove_dir(Path::new(&pasted).parent().unwrap()).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn previews_reject_links_including_parent_links() {
        use std::os::unix::fs::symlink;
        let files = Selections::default();
        let pasted = files.paste(PNG).unwrap();
        let root = Path::new(&pasted).parent().unwrap();
        let link = root.join("link.png");
        let dir = root.join("alias");
        symlink(&pasted, &link).unwrap();
        symlink(root, &dir).unwrap();
        let alias = dir.join(Path::new(&pasted).file_name().unwrap());
        for path in [&link, &alias] {
            let name = path.to_str().unwrap().to_owned();
            files.remember(std::slice::from_ref(&name));
            assert!(files.preview(&name).is_err());
        }
        fs::remove_file(link).unwrap();
        fs::remove_file(dir).unwrap();
        files.cleanup();
    }
}
