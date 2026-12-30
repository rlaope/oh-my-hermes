#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod appearance;
mod attachments;
mod dictation;
mod links;
#[cfg(target_os = "macos")]
mod menu;
mod runtime;
mod setup;
mod updates;
mod wallpaper;

use serde_json::Value;
use std::{
    env,
    fs::{self, OpenOptions},
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, ChildStdin, Command, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Mutex,
    },
    thread,
    time::Duration,
};
use tauri::{Emitter, Manager};
use tauri_plugin_dialog::DialogExt;

const MAX_STDOUT_LINE: usize = 16 * 1024 * 1024;
const MAX_STDERR_LOG: u64 = 256 * 1024;
const MAX_SHEBANG_BYTES: u64 = 4096;

// A single, app-owned stdio client. The adapter owns its Hermes attachment.
// Closing stdin lets it detach without ever killing the person's gateway.
#[derive(Default)]
struct Client {
    process: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    generation: AtomicU64,
    ui_ready: AtomicBool,
    close_allowed: AtomicBool,
}

pub(crate) fn should_intercept_close(app: &tauri::AppHandle) -> bool {
    let client = app.state::<Client>();
    client.ui_ready.load(Ordering::Acquire) && !client.close_allowed.load(Ordering::Acquire)
}

impl Client {
    fn restart(&self, start: impl FnOnce() -> Result<Child, String>) -> Result<(), String> {
        let mut lock = self
            .process
            .try_lock()
            .map_err(|_| "Adapter busy. Try reconnecting again.")?;
        self.generation.fetch_add(1, Ordering::AcqRel);
        let old_stdin = self.stdin.lock().unwrap_or_else(|e| e.into_inner()).take();
        let old_child = lock.take();
        drop(lock);
        drop(old_stdin);
        if let Some(child) = old_child {
            detach(child);
        }
        let mut child = start()?;
        let stdin = child.stdin.take();
        let mut lock = self.process.lock().unwrap_or_else(|e| e.into_inner());
        *self.stdin.lock().unwrap_or_else(|e| e.into_inner()) = stdin;
        *lock = Some(child);
        Ok(())
    }
}

fn detach(mut child: Child) {
    drop(child.stdin.take());
    for _ in 0..40 {
        if matches!(child.try_wait(), Ok(Some(_))) {
            return;
        }
        thread::sleep(Duration::from_millis(50));
    }
    let _ = child.kill();
    let _ = child.wait();
}

fn interpreter(home: &Path) -> Result<PathBuf, String> {
    let mut dirs = runtime::bins(home);
    dirs.extend(
        env::split_paths(&env::var_os("PATH").unwrap_or_default()).filter(|p| p.is_absolute()),
    );
    #[cfg(unix)]
    dirs.extend([
        PathBuf::from("/opt/homebrew/bin"),
        PathBuf::from("/usr/local/bin"),
    ]);
    interpreter_from(home, &dirs)
}

fn interpreter_from(home: &Path, dirs: &[PathBuf]) -> Result<PathBuf, String> {
    if let Some(python) = env::var_os("OMH_DESKTOP_PYTHON").map(PathBuf::from) {
        return (python.is_absolute() && python.is_file())
            .then_some(python)
            .ok_or_else(|| "OMH_DESKTOP_PYTHON must name an existing absolute path.".into());
    }
    let omh = if cfg!(windows) { "omh.exe" } else { "omh" };
    for dir in dirs {
        if let Ok(entry) = fs::canonicalize(dir.join(omh)) {
            if let Some(folder) = entry.parent() {
                let sibling = folder.join(if cfg!(windows) {
                    "python.exe"
                } else {
                    "python"
                });
                if sibling.is_file()
                    && folder
                        .parent()
                        .is_some_and(|p| p.join("pyvenv.cfg").is_file())
                {
                    return Ok(sibling);
                }
            }
            // pipx/uv may copy the launcher instead of symlinking it.
            let mut head = Vec::new();
            if fs::File::open(&entry)
                .and_then(|file| file.take(MAX_SHEBANG_BYTES).read_to_end(&mut head))
                .is_ok()
            {
                let script = String::from_utf8_lossy(&head);
                if let Some(path) = script.lines().next().and_then(|s| s.strip_prefix("#!")) {
                    let python = PathBuf::from(path.trim());
                    if python.is_absolute()
                        && python.is_file()
                        && python
                            .file_name()
                            .is_some_and(|n| n.to_string_lossy().starts_with("python"))
                    {
                        return Ok(python);
                    }
                }
            }
        }
    }
    // The official installer uses venv directly before its first managed update.
    runtime::managed_python(home).ok_or_else(||
        "OMH was not found. Install OMH, or launch with OMH_DESKTOP_PYTHON set to its Python interpreter.".into())
}

fn read_bounded_line<R: BufRead>(
    reader: &mut R,
    buf: &mut Vec<u8>,
    limit: usize,
) -> std::io::Result<Option<bool>> {
    buf.clear();
    let mut oversized = false;
    loop {
        let available = reader.fill_buf()?;
        if available.is_empty() {
            return Ok((!buf.is_empty() || oversized).then_some(!oversized));
        }
        let newline = available.iter().position(|&b| b == b'\n');
        let take = newline.map_or(available.len(), |pos| pos + 1);
        if !oversized {
            if buf.len() + take > limit {
                oversized = true;
                buf.clear();
            } else {
                buf.extend_from_slice(&available[..take]);
            }
        }
        reader.consume(take);
        if newline.is_some() {
            return Ok(Some(!oversized));
        }
    }
}

fn spawn_stderr_logger(app: &tauri::AppHandle, mut stderr: std::process::ChildStderr) {
    let log_path = app
        .path()
        .app_local_data_dir()
        .ok()
        .map(|dir| dir.join("adapter.log"));
    thread::spawn(move || {
        let mut out = log_path.and_then(|path| {
            let parent = path.parent()?;
            fs::create_dir_all(parent).ok()?;
            if path.is_symlink() {
                return None;
            }
            if fs::metadata(&path).is_ok_and(|m| m.len() >= MAX_STDERR_LOG) {
                let _ = fs::write(&path, b"");
            }
            let mut opts = OpenOptions::new();
            opts.create(true).append(true);
            #[cfg(unix)]
            {
                use std::os::unix::fs::OpenOptionsExt;
                opts.mode(0o600);
            }
            opts.open(&path).ok()
        });
        let mut written = out
            .as_ref()
            .and_then(|f| f.metadata().ok().map(|m| m.len()))
            .unwrap_or(0);
        let mut buf = [0u8; 4096];
        loop {
            match stderr.read(&mut buf) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    if let Some(file) = out.as_mut() {
                        if written + n as u64 <= MAX_STDERR_LOG {
                            let _ = file.write_all(&buf[..n]);
                            written += n as u64;
                        }
                    }
                }
            }
        }
    });
}

fn launch(app: &tauri::AppHandle) -> Result<Child, String> {
    let home = app.path().home_dir().map_err(|e| e.to_string())?;
    let python = interpreter(&home)?;
    let mut path = runtime::bins(&home);
    path.push(home.join(".cargo/bin"));
    path.extend(
        env::split_paths(&env::var_os("PATH").unwrap_or_default()).filter(|p| p.is_absolute()),
    );
    #[cfg(unix)]
    path.extend([
        PathBuf::from("/opt/homebrew/bin"),
        PathBuf::from("/usr/local/bin"),
    ]);
    let script = if cfg!(debug_assertions) {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../adapter/bridge.py")
    } else {
        app.path()
            .resource_dir()
            .map_err(|e| e.to_string())?
            .join("adapter/bridge.py")
    };
    if !script.is_file() {
        return Err("The desktop adapter is missing from this installation.".into());
    }
    let mut cmd = Command::new(python);
    #[cfg(target_os = "linux")]
    {
        runtime::host_env(&mut cmd);
        if let Some(root) = runtime::appdir() {
            path.retain(|entry| !entry.starts_with(&root));
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x08000000);
    }
    let mut child = cmd
        .args(["-I", "-B", "-u", "-X", "utf8"])
        .arg(script)
        .env("PATH", env::join_paths(path).map_err(|e| e.to_string())?)
        .current_dir(home)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("OMH could not start. {e}"))?;
    let stdout = child.stdout.take().ok_or("Missing adapter output")?;
    if let Some(stderr) = child.stderr.take() {
        spawn_stderr_logger(app, stderr);
    }
    let handle = app.clone();
    let pid = child.id();
    let generation = app.state::<Client>().generation.load(Ordering::Acquire);
    thread::spawn(move || {
        let client = handle.state::<Client>();
        let mut reader = BufReader::new(stdout);
        let mut line = Vec::new();
        while let Ok(Some(valid)) = read_bounded_line(&mut reader, &mut line, MAX_STDOUT_LINE) {
            if client.generation.load(Ordering::Acquire) != generation {
                break;
            }
            if !valid {
                continue;
            }
            let text = String::from_utf8_lossy(&line);
            if let Ok(msg) = serde_json::from_str::<Value>(text.trim_end()) {
                if msg.is_object() {
                    let _ = handle.emit_to("main", "omh-message", msg);
                }
            }
        }
        let mut lock = client.process.lock().unwrap_or_else(|e| e.into_inner());
        if client.generation.load(Ordering::Acquire) == generation
            && lock.as_ref().is_some_and(|c| c.id() == pid)
        {
            if let Some(child) = lock.take() {
                drop(lock);
                let _ = client.stdin.lock().unwrap_or_else(|e| e.into_inner()).take();
                let _ = handle.emit_to("main", "omh-disconnected", ());
                detach(child);
            }
        }
    });
    Ok(child)
}

#[tauri::command]
async fn send(app: tauri::AppHandle, request: Value) -> Result<(), String> {
    app.state::<Client>().ui_ready.store(true, Ordering::Release);
    app.state::<attachments::Selections>().authorize(&request)?;
    let mut bytes = serde_json::to_vec(&request).map_err(|e| e.to_string())?;
    if bytes.len() > 4 * 1024 * 1024 {
        return Err("The request exceeds 4 MiB.".into());
    }
    bytes.push(b'\n');
    let is_env = request["method"] == "environment";
    tauri::async_runtime::spawn_blocking(move || {
        let client = app.state::<Client>();
        {
            let mut proc_lock = client.process.lock().unwrap_or_else(|e| e.into_inner());
            if proc_lock.is_none() {
                if !is_env {
                    return Err("Connection lost. Reconnect to Hermes.".into());
                }
                let mut child = launch(&app)?;
                let stdin = child.stdin.take().ok_or("Missing adapter input")?;
                *client.stdin.lock().unwrap_or_else(|e| e.into_inner()) = Some(stdin);
                *proc_lock = Some(child);
            }
        }
        let mut stdin_lock = client.stdin.lock().unwrap_or_else(|e| e.into_inner());
        let pipe = stdin_lock.as_mut().ok_or("Adapter closed")?;
        pipe.write_all(&bytes)
            .and_then(|_| pipe.flush())
            .map_err(|_| "Connection interrupted".into())
    })
    .await
    .map_err(|_| "Connection interrupted".to_string())?
}

// Close only our private adapter's stdin and launch a new interpreter. The
// renderer explicitly re-discovers profiles and reconnects after this returns.
#[tauri::command]
async fn desktop_reconnect(app: tauri::AppHandle) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        let _busy = updates::exclusive()?;
        app.state::<Client>().restart(|| launch(&app))
    })
    .await
    .map_err(|_| "Could not restart the desktop adapter. Reopen the app.")?
}

#[tauri::command]
async fn select_paths(app: tauri::AppHandle, folder: bool) -> Vec<String> {
    tauri::async_runtime::spawn_blocking(move || {
        let dialog = app.dialog().file();
        let paths = if folder {
            dialog.blocking_pick_folder().map(|p| vec![p])
        } else {
            dialog.blocking_pick_files()
        };
        let chosen = paths
            .unwrap_or_default()
            .into_iter()
            .filter_map(|p| p.into_path().ok())
            .map(|p| p.to_string_lossy().into_owned())
            .collect::<Vec<_>>();
        if !folder {
            app.state::<attachments::Selections>().remember(&chosen);
        }
        chosen
    })
    .await
    .unwrap_or_default()
}

#[tauri::command]
fn desktop_close_window(app: tauri::AppHandle, window: tauri::Window) -> Result<(), String> {
    app.state::<Client>()
        .close_allowed
        .store(true, Ordering::Release);
    window.close().map_err(|err| err.to_string())
}

fn main() {
    let builder = tauri::Builder::default();
    #[cfg(target_os = "macos")]
    let builder = builder.menu(menu::build).on_menu_event(menu::dispatch);
    builder
        .plugin(tauri_plugin_dialog::init())
        .manage(Client::default())
        .manage(attachments::Selections::default())
        .plugin(
            tauri::plugin::Builder::<tauri::Wry>::new("desktop-navigation")
                .on_navigation(|view, url| view.label() != "main" || links::main_navigation(url))
                .build(),
        )
        .on_window_event(links::on_window_event)
        .invoke_handler(links::main_only(tauri::generate_handler![
            appearance::desktop_icon,
            appearance::desktop_transparency,
            wallpaper::desktop_wallpaper,
            links::desktop_open_link,
            send,
            select_paths,
            desktop_close_window,
            desktop_reconnect,
            updates::desktop_update,
            updates::maintenance::desktop_check_updates,
            updates::maintenance::desktop_restart,
            updates::desktop_marketplace,
            setup::desktop_setup,
            attachments::paste_png,
            attachments::selection_preview,
            attachments::release_selection,
            dictation::start_dictation,
            dictation::end_dictation
        ]))
        .build(tauri::generate_context!())
        .expect("Unable to open Oh-My-Hermes")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                app.state::<attachments::Selections>().cleanup();
                let client = app.state::<Client>();
                drop(client.stdin.lock().unwrap_or_else(|e| e.into_inner()).take());
                let child = client.process.lock().unwrap_or_else(|e| e.into_inner()).take();
                if let Some(child) = child {
                    detach(child);
                }
            }
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn read_bounded_line_skips_oversized_and_preserves_following_frames() {
        let mut input = std::io::Cursor::new(b"small\n0123456789abcdef\nok\n");
        let mut buf = Vec::new();
        assert_eq!(read_bounded_line(&mut input, &mut buf, 10).unwrap(), Some(true));
        assert_eq!(buf, b"small\n");
        assert_eq!(read_bounded_line(&mut input, &mut buf, 10).unwrap(), Some(false));
        assert_eq!(read_bounded_line(&mut input, &mut buf, 10).unwrap(), Some(true));
        assert_eq!(buf, b"ok\n");
        assert_eq!(read_bounded_line(&mut input, &mut buf, 10).unwrap(), None);
    }
}
