//! A user-picked background is separate from attachment grants. The renderer
//! only sees a normalized JPEG, never a path, grant, or the selected file.
use serde_json::Value;

#[cfg(target_os = "macos")]
mod mac {
    use super::*;
    use std::{
        ffi::{c_char, CStr, CString},
        os::unix::ffi::OsStrExt,
        path::Path,
        sync::Mutex,
    };
    use tauri::Manager;
    use tauri_plugin_dialog::DialogExt;

    static BUSY: Mutex<()> = Mutex::new(());
    const STORAGE: &str = "Cannot access the saved background. Try choosing another image.";
    const INVALID: &str =
        "Choose a still PNG, JPEG, WebP or HEIC image up to 32 MiB and 64 megapixels.";

    extern "C" {
        fn omh_wallpaper(
            root: *const c_char,
            picked: *const c_char,
            clear: bool,
            result: *mut *mut c_char,
        ) -> i32;
        fn omh_wallpaper_free(encoded: *mut c_char);
    }

    pub(super) enum Action<'a> {
        Pick(&'a Path),
        Load,
        Clear,
    }

    pub(super) fn update(root: &Path, action: Action<'_>) -> Result<Value, String> {
        let root = CString::new(root.as_os_str().as_bytes()).map_err(|_| STORAGE)?;
        let picked = match action {
            Action::Pick(path) if path.is_absolute() => {
                Some(CString::new(path.as_os_str().as_bytes()).map_err(|_| INVALID)?)
            }
            Action::Pick(_) => return Err(INVALID.into()),
            _ => None,
        };
        let mut data = std::ptr::null_mut();
        // SAFETY: the native call is synchronous. Both C strings outlive the
        // call, and only a successful read transfers a non-null, owned buffer.
        let status = unsafe {
            omh_wallpaper(
                root.as_ptr(),
                picked.as_ref().map_or(std::ptr::null(), |s| s.as_ptr()),
                matches!(action, Action::Clear),
                &mut data,
            )
        };
        match status {
            0 => (),
            1 => return Err(INVALID.into()),
            _ => return Err(STORAGE.into()),
        }
        let image = if data.is_null() {
            String::new()
        } else {
            // SAFETY: wallpaper.m returns an owned NUL-terminated ASCII string.
            let encoded = unsafe { CStr::from_ptr(data) }.to_string_lossy();
            let url = format!("data:image/jpeg;base64,{encoded}");
            unsafe { omh_wallpaper_free(data) };
            url
        };
        Ok(serde_json::json!({"ok": true, "image": image}))
    }

    pub(super) fn run(app: tauri::AppHandle, action: &str) -> Result<Value, String> {
        let _busy = BUSY
            .try_lock()
            .map_err(|_| "Another background change is in progress.")?;
        let root = app.path().app_local_data_dir().map_err(|_| STORAGE)?;
        match action {
            "load" => update(&root, Action::Load),
            "clear" => update(&root, Action::Clear),
            "pick" => {
                let Some(file) = app
                    .dialog()
                    .file()
                    .set_title("Choose a chat background")
                    .add_filter("Images", &["png", "jpg", "jpeg", "webp", "heic", "heif"])
                    .blocking_pick_file()
                else {
                    return Ok(serde_json::json!({"ok": true, "cancelled": true, "image": ""}));
                };
                let path = file.into_path().map_err(|_| INVALID)?;
                update(&root, Action::Pick(&path))
            }
            _ => Err("Unknown background action.".into()),
        }
    }
}

#[tauri::command]
pub async fn desktop_wallpaper(
    window: tauri::WebviewWindow,
    action: String,
) -> Result<Value, String> {
    if window.label() != "main" {
        return Err("Open background settings in the main window.".into());
    }
    #[cfg(target_os = "macos")]
    {
        use tauri::Manager;
        let app = window.app_handle().clone();
        tauri::async_runtime::spawn_blocking(move || mac::run(app, &action))
            .await
            .map_err(|_| "Background selection was interrupted.")?
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = action;
        Err("Local image backgrounds require macOS.".into())
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::mac::{update, Action::*};
    use std::{
        fs,
        os::unix::fs::{symlink, PermissionsExt},
        path::PathBuf,
        process::Command,
        sync::atomic::{AtomicU64, Ordering},
    };

    struct Temp(PathBuf);

    impl Temp {
        fn new() -> Self {
            static NUMBER: AtomicU64 = AtomicU64::new(0);
            let path = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "omh-wallpaper-{}-{}",
                std::process::id(),
                NUMBER.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&path).unwrap();
            Self(path)
        }
    }

    impl Drop for Temp {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn image_is_downsampled_and_restored_without_the_original_or_its_metadata() {
        let temp = Temp::new();
        let root = temp.0.join("Library/Application Support/Desktop");
        let saved = root.join("chat-background.jpg");
        assert_eq!(update(&root, Load).unwrap()["image"], "");
        assert_eq!(update(&root, Clear).unwrap()["image"], "");
        assert!(!root.exists());

        // Enlarge a bundled test input using macOS' own image utility.
        let source = temp.0.join("source.png");
        assert!(Command::new("/usr/bin/sips")
            .args(["-z", "1700", "3400", "icons/icon.png", "--out"])
            .arg(&source)
            .output()
            .unwrap()
            .status
            .success());
        let before = fs::read(&source).unwrap();
        let reply = update(&root, Pick(&source)).unwrap();
        assert_eq!(fs::read(&source).unwrap(), before);
        fs::remove_file(&source).unwrap();
        assert!(reply["image"]
            .as_str()
            .unwrap()
            .starts_with("data:image/jpeg;base64,/9j/"));
        assert_eq!(update(&root, Load).unwrap(), reply);
        assert_eq!(
            fs::metadata(&saved).unwrap().permissions().mode() & 0o777,
            0o600
        );
        let jpeg = fs::read(&saved).unwrap();
        assert!(jpeg.len() < 4 * 1024 * 1024);
        let dimensions = jpeg
            .windows(9)
            .find(|b| b[0] == 0xff && matches!(b[1], 0xc0 | 0xc2))
            .unwrap();
        assert_eq!(&dimensions[5..9], &[5, 0, 10, 0]); // 1280 high × 2560 wide

        let comment = b"private source note";
        let tagged = temp.0.join("tagged.jpg");
        let mut data = vec![0xff, 0xd8, 0xff, 0xfe, 0, comment.len() as u8 + 2];
        data.extend_from_slice(comment);
        data.extend_from_slice(&jpeg[2..]);
        fs::write(&tagged, &data).unwrap();
        update(&root, Pick(&tagged)).unwrap();
        assert!(!fs::read(&saved)
            .unwrap()
            .windows(comment.len())
            .any(|w| w == comment));
        assert_eq!(update(&root, Clear).unwrap()["image"], "");
        assert_eq!(fs::read(tagged).unwrap(), data);
        assert!(!saved.exists());
    }

    #[test]
    fn invalid_selections_preserve_previous_image_and_malformed_cache_is_not_returned() {
        let temp = Temp::new();
        let root = temp.0.join("Desktop");
        let source = temp.0.join("source.png");
        fs::write(&source, include_bytes!("../icons/icon.png")).unwrap();
        let good = update(&root, Pick(&source)).unwrap();
        let broken = temp.0.join("broken.jpg");
        fs::write(&broken, b"<svg/>").unwrap();
        let huge = temp.0.join("oversize.png");
        fs::File::create(&huge)
            .unwrap()
            .set_len(33 * 1024 * 1024)
            .unwrap();
        let link = temp.0.join("link.png");
        symlink(&source, &link).unwrap();
        for file in [&link, &huge, &broken, &root, &temp.0.join("missing.png")] {
            let error = update(&root, Pick(file)).unwrap_err();
            assert!(!error.contains(temp.0.to_str().unwrap()));
            assert_eq!(update(&root, Load).unwrap(), good);
        }
        let saved = root.join("chat-background.jpg");
        let bytes = fs::read(&saved).unwrap();
        fs::write(&broken, &bytes[..bytes.len() / 2]).unwrap();
        assert!(update(&root, Pick(&broken)).is_err());
        assert!(update(&root, Pick(&saved)).is_err());
        assert_eq!(update(&root, Load).unwrap(), good);
        fs::write(&saved, b"\xff\xd8bad data\xff\xd9").unwrap();
        assert!(update(&root, Load).is_err());
        update(&root, Clear).unwrap();
        assert!(!saved.exists());
    }

    #[test]
    fn linked_directory_or_cache_cannot_be_read_overwritten_or_cleared() {
        let temp = Temp::new();
        let root = temp.0.join("Desktop");
        let linked = temp.0.join("Alias");
        fs::create_dir(&root).unwrap();
        symlink(&root, &linked).unwrap();
        let source = temp.0.join("source.png");
        let image = include_bytes!("../icons/icon.png");
        fs::write(&source, image).unwrap();
        for action in [Pick(&source), Load, Clear] {
            assert!(update(&linked, action).is_err());
        }
        let saved = root.join("chat-background.jpg");
        symlink(&source, &saved).unwrap();
        for action in [Pick(&source), Load, Clear] {
            assert!(update(&root, action).is_err());
        }
        assert!(saved.is_symlink());
        assert_eq!(fs::read(&source).unwrap(), image);
    }
}
