//! Only the native picker, an actual OS drop, or an explicit image paste
//! can grant a path. An IPC array of strings is never itself authority.
use serde_json::Value;
use std::{
    collections::HashMap,
    fs::{self, OpenOptions},
    io::Write,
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

#[derive(PartialEq, Eq)]
struct Fingerprint {
    path: PathBuf,
    modified: SystemTime,
    length: u64,
    #[cfg(unix)]
    identity: (u64, u64),
}

fn fingerprint(path: &Path) -> Option<Fingerprint> {
    #[cfg(unix)]
    use std::os::unix::fs::MetadataExt;
    let meta = fs::symlink_metadata(path).ok()?;
    if !path.is_absolute() || !meta.is_file() {
        return None;
    }
    Some(Fingerprint {
        path: path.canonicalize().ok()?,
        modified: meta.modified().ok()?,
        length: meta.len(),
        #[cfg(unix)]
        identity: (meta.dev(), meta.ino()),
    })
}

#[derive(Default)]
struct Grants {
    paths: HashMap<String, Fingerprint>,
    // Only files created here may ever be deleted.
    pastes: HashMap<String, u64>,
    temp: Option<PathBuf>,
    number: usize,
}

#[derive(Default)]
pub struct Selections(Mutex<Grants>);

impl Selections {
    pub fn remember(&self, paths: &[String]) {
        let Ok(mut state) = self.0.lock() else { return };
        for name in paths.iter().take(MAX_FILES) {
            if let Some(file) = fingerprint(Path::new(name)) {
                state.paths.insert(name.clone(), file);
            }
        }
    }

    pub fn authorize(&self, request: &Value) -> Result<(), String> {
        if request["method"] == "connect" {
            self.cleanup();
        }
        let Some(files) = request["params"].get("attachments") else {
            return Ok(());
        };
        let files = files.as_array().ok_or(RESELECT)?;
        if request["method"] != "prompt.submit" || files.len() > MAX_FILES {
            return Err("Attach up to 12 files to a regular message.".into());
        }
        let state = self.0.lock().map_err(|_| RESELECT)?;
        let mut total = 0;
        for file in files {
            let name = file.as_str().ok_or(RESELECT)?;
            let granted = state.paths.get(name).ok_or(RESELECT)?;
            if fingerprint(Path::new(name)).as_ref() != Some(granted) {
                return Err(RESELECT.into());
            }
            if granted.length > MAX_FILE {
                return Err("An attachment exceeds 20 MiB.".into());
            }
            total += granted.length;
            if total > MAX_TOTAL {
                return Err("The attachments exceed 40 MiB combined.".into());
            }
        }
        Ok(())
    }

    pub fn cleanup(&self) {
        if let Ok(mut state) = self.0.lock() {
            for (path, _) in state.pastes.drain() {
                let _ = fs::remove_file(path);
            }
            if let Some(dir) = state.temp.take() {
                let _ = fs::remove_dir(dir);
            }
            state.paths.clear();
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
            || state.pastes.values().sum::<u64>() + png.len() as u64 > MAX_TOTAL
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
        state.paths.insert(name.clone(), stamp);
        state.pastes.insert(name.clone(), png.len() as u64);
        Ok(name)
    }

    fn release(&self, paths: Vec<String>) {
        if let Ok(mut state) = self.0.lock() {
            for name in paths {
                state.paths.remove(&name);
                if state.pastes.remove(&name).is_some() {
                    let _ = fs::remove_file(name);
                }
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
pub fn paste_png(
    request: ipc::Request<'_>,
    state: State<'_, Selections>,
) -> Result<String, String> {
    match request.body() {
        ipc::InvokeBody::Raw(png) => state.paste(png),
        _ => Err("Paste a PNG image.".into()),
    }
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
        files.authorize(&json!({"method":"connect"})).unwrap();
        assert!(!Path::new(&second).exists());
    }
}
