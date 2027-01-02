#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod adapter_pipe;
mod appearance;
mod attachments;
mod dictation;
mod links;
mod media_stream;
#[cfg(target_os = "macos")]
mod menu;
mod preview;
mod runtime;
mod setup;
#[cfg(all(target_os = "macos", target_arch = "aarch64"))]
mod speech;
mod updates;
mod wallpaper;
mod window_state;

use adapter_pipe::Adapter;
use serde_json::Value;
use std::{
    env,
    fs::{self, OpenOptions},
    io::{BufRead, BufReader, Read, Write},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        mpsc::Receiver,
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};
use tauri::Manager;
use tauri_plugin_dialog::DialogExt;

const MAX_STDOUT_LINE: usize = 16 * 1024 * 1024;
const MAX_STDERR_LOG: u64 = 256 * 1024;
const MAX_DIAGNOSTICS_LOG: u64 = 32 * 1024;
const MAX_SHEBANG_BYTES: u64 = 4096;

// A single, app-owned stdio client. The adapter owns its Hermes attachment.
// Closing stdin lets it detach without ever killing the person's gateway.
#[derive(Default)]
struct Client {
    process: Mutex<Option<Adapter>>,
    generation: Arc<AtomicU64>,
    // Serialize launches with exit, without holding the process lock while reaping.
    exiting: Mutex<bool>,
    ui_ready: AtomicBool,
    close_allowed: AtomicBool,
}

pub(crate) fn should_intercept_close(app: &tauri::AppHandle) -> bool {
    let client = app.state::<Client>();
    client.ui_ready.load(Ordering::Acquire) && !client.close_allowed.load(Ordering::Acquire)
}

impl Client {
    fn begin_launch(&self) -> Result<MutexGuard<'_, bool>, String> {
        let guard = self
            .exiting
            .try_lock()
            .map_err(|_| "Adapter busy. Try reconnecting again.")?;
        if *guard {
            return Err("Desktop is closing.".into());
        }
        Ok(guard)
    }

    fn take(&self, generation: u64, pid: u32) -> Option<Adapter> {
        let mut lock = self.process.lock().expect("client lock");
        if self.generation.load(Ordering::Acquire) != generation || lock.as_ref()?.id() != pid {
            return None;
        }
        self.generation.fetch_add(1, Ordering::AcqRel);
        lock.take()
    }

    fn stop(&self) {
        let old = {
            let mut lock = self.process.lock().expect("client lock");
            self.generation.fetch_add(1, Ordering::AcqRel);
            lock.take()
        };
        if let Some(adapter) = old {
            adapter.detach();
        }
    }

    fn shutdown(&self) {
        let mut exiting = self.exiting.lock().expect("client lifecycle");
        *exiting = true;
        self.stop();
    }

    fn restart(&self, start: impl FnOnce() -> Result<Child, String>) -> Result<(), String> {
        let _launch = self.begin_launch()?;
        self.stop();
        let mut lock = self.process.lock().map_err(|_| "Adapter busy")?;
        *lock = Some(Adapter::new(start()?, self.generation.clone())?);
        Ok(())
    }

    fn enqueue(
        &self,
        bytes: Vec<u8>,
        discover: bool,
        start: impl FnOnce() -> Result<Child, String>,
    ) -> Result<(Receiver<()>, u64, u32), String> {
        let mut lock = self.process.lock().map_err(|_| "Adapter busy")?;
        if lock.is_none() {
            if !discover {
                return Err("Connection lost. Reconnect to Hermes.".into());
            }
            // Never wait for a reconnect while holding the process lock.
            let _launch = self.begin_launch()?;
            self.generation.fetch_add(1, Ordering::AcqRel);
            *lock = Some(Adapter::new(start()?, self.generation.clone())?);
        }
        let adapter = lock.as_ref().ok_or("Adapter closed")?;
        Ok((
            adapter.enqueue(bytes)?,
            self.generation.load(Ordering::Acquire),
            adapter.id(),
        ))
    }
}

fn detach(mut child: Child) {
    drop(child.stdin.take());
    // Timers can be coalesced on background macOS processes. Bound the grace
    // period by elapsed time, not the number of times the thread woke up.
    let deadline = Instant::now() + Duration::from_secs(2);
    while Instant::now() < deadline {
        if matches!(child.try_wait(), Ok(Some(_))) {
            return;
        }
        let remaining = deadline.saturating_duration_since(Instant::now());
        thread::sleep(remaining.min(Duration::from_millis(50)));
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
    let Some(stdout) = child.stdout.take() else {
        detach(child);
        return Err("Missing adapter output".into());
    };
    if let Some(stderr) = child.stderr.take() {
        spawn_stderr_logger(app, stderr);
    }
    let handle = app.clone();
    let pid = child.id();
    let generation = app.state::<Client>().generation.load(Ordering::Acquire);
    let reader = thread::Builder::new()
        .name("desktop-output".into())
        .spawn(move || {
            let client = handle.state::<Client>();
            let mut buf_reader = BufReader::new(stdout);
            let mut line = Vec::new();
            while let Ok(Some(valid)) =
                read_bounded_line(&mut buf_reader, &mut line, MAX_STDOUT_LINE)
            {
                if client.generation.load(Ordering::Acquire) != generation {
                    break;
                }
                if !valid {
                    continue;
                }
                let text = String::from_utf8_lossy(&line);
                if let Ok(mut msg) = serde_json::from_str::<Value>(text.trim_end()) {
                    if msg.is_object() {
                        media_stream::rewrite_adapter_message(&handle, &mut msg);
                        links::emit_to_app_windows(&handle, "omh-message", msg);
                    }
                }
            }
            disconnected(&handle, generation, pid);
        });
    if reader.is_err() {
        detach(child);
        return Err("Could not start adapter output.".into());
    }
    Ok(child)
}

fn disconnected(app: &tauri::AppHandle, generation: u64, pid: u32) {
    if let Some(adapter) = app.state::<Client>().take(generation, pid) {
        links::emit_to_app_windows(app, "omh-disconnected", Value::Null);
        adapter.detach();
    }
}

#[tauri::command]
async fn send(app: tauri::AppHandle, request: Value) -> Result<(), String> {
    app.state::<Client>().ui_ready.store(true, Ordering::Release);
    if matches!(request["method"].as_str(), Some("connect" | "offline"))
        && request["params"]["recovering"] != true
    {
        app.state::<media_stream::MediaStreamState>().clear();
    }
    app.state::<attachments::Selections>().authorize(&request)?;
    let mut bytes = serde_json::to_vec(&request).map_err(|e| e.to_string())?;
    if bytes.len() > 4 * 1024 * 1024 {
        return Err("The request exceeds 4 MiB.".into());
    }
    bytes.push(b'\n');
    let (receipt, generation, pid) =
        app.state::<Client>()
            .enqueue(bytes, request["method"] == "environment", || launch(&app))?;
    tauri::async_runtime::spawn_blocking(move || {
        let result = adapter_pipe::written(receipt, adapter_pipe::WRITE_TIMEOUT);
        if result.is_err() {
            disconnected(&app, generation, pid);
        }
        result
    })
    .await
    .map_err(|_| "Adapter input interrupted.")?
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
    window_state::flush(&app);
    app.state::<Client>()
        .close_allowed
        .store(true, Ordering::Release);
    window.close().map_err(|err| err.to_string())
}

fn redact_secret_tokens(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for line in input.split_inclusive('\n') {
        let mut cursor = 0usize;
        let bytes = line.as_bytes();
        while cursor < bytes.len() {
            let rest = &line[cursor..];
            let secret_prefix = [
                "sk-proj-",
                "sk-ant-",
                "sk-",
                "ghp_",
                "gho_",
                "ghu_",
                "ghs_",
                "ghr_",
                "github_pat_",
                "xoxb-",
                "xoxp-",
                "xoxa-",
                "xoxr-",
                "xoxs-",
                "AKIA",
            ]
            .iter()
            .find(|prefix| rest.starts_with(**prefix));
            if let Some(prefix) = secret_prefix {
                let tail_len = rest[prefix.len()..]
                    .bytes()
                    .take_while(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
                    .count();
                if tail_len >= 12 {
                    out.push_str("[REDACTED]");
                    cursor += prefix.len() + tail_len;
                    continue;
                }
            }
            if rest
                .get(..7)
                .is_some_and(|head| head.eq_ignore_ascii_case("bearer "))
            {
                let token_len = rest[7..]
                    .bytes()
                    .take_while(|b| !b.is_ascii_whitespace() && !matches!(b, b'"' | b'\'' | b',' | b'}'))
                    .count();
                if token_len >= 12 {
                    out.push_str("Bearer [REDACTED]");
                    cursor += 7 + token_len;
                    continue;
                }
            }
            let ch = rest.chars().next().unwrap();
            out.push(ch);
            cursor += ch.len_utf8();
        }
    }
    out
}

fn read_diagnostics_log(path: &Path) -> (String, u64, bool) {
    let Ok(meta) = fs::symlink_metadata(path) else {
        return (String::new(), 0, false);
    };
    if !meta.file_type().is_file() {
        return (String::new(), 0, false);
    }
    let total = meta.len();
    let Ok(mut file) = fs::File::open(path) else {
        return (String::new(), total, false);
    };
    let truncated = total > MAX_DIAGNOSTICS_LOG;
    if truncated {
        use std::io::Seek;
        let _ = file.seek(std::io::SeekFrom::End(-(MAX_DIAGNOSTICS_LOG as i64)));
    }
    let mut buf = Vec::new();
    let _ = file.take(MAX_DIAGNOSTICS_LOG).read_to_end(&mut buf);
    let raw = String::from_utf8_lossy(&buf);
    let text = if truncated {
        raw.split_once('\n').map_or(raw.as_ref(), |(_, tail)| tail)
    } else {
        raw.as_ref()
    };
    (redact_secret_tokens(text), total, truncated)
}

#[tauri::command]
fn desktop_attention(window: tauri::Window, critical: Option<bool>) {
    if window.is_focused().unwrap_or(true) {
        return;
    }
    let kind = if critical.unwrap_or(false) {
        tauri::UserAttentionType::Critical
    } else {
        tauri::UserAttentionType::Informational
    };
    let _ = window.request_user_attention(Some(kind));
}

#[tauri::command]
fn desktop_diagnostics(app: tauri::AppHandle) -> Value {
    let adapter_running = app
        .state::<Client>()
        .process
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .is_some();
    let (log, log_bytes, truncated) = app
        .path()
        .app_local_data_dir()
        .ok()
        .map(|dir| read_diagnostics_log(&dir.join("adapter.log")))
        .unwrap_or_else(|| (String::new(), 0, false));
    serde_json::json!({
        "version": env!("CARGO_PKG_VERSION"),
        "os": env::consts::OS,
        "arch": env::consts::ARCH,
        "adapterRunning": adapter_running,
        "log": log,
        "logBytes": log_bytes,
        "truncated": truncated,
    })
}

fn main() {
    let builder = tauri::Builder::default();
    #[cfg(target_os = "macos")]
    let builder = builder.menu(menu::build).on_menu_event(menu::dispatch);
    builder
        .plugin(tauri_plugin_dialog::init())
        .manage(Client::default())
        .manage(attachments::Selections::default())
        .manage(media_stream::MediaStreamState::default())
        .manage(window_state::WindowState::default())
        .manage(preview::PreviewState::default())
        .setup(|app| {
            window_state::restore(app);
            Ok(())
        })
        .plugin(
            tauri::plugin::Builder::<tauri::Wry>::new("desktop-navigation")
                .on_navigation(|view, url| {
                    !links::is_app_window(view.label()) || links::main_navigation(url)
                })
                .build(),
        )
        .on_window_event(links::on_window_event)
        .invoke_handler(links::main_only(tauri::generate_handler![
            appearance::desktop_icon,
            appearance::desktop_transparency,
            appearance::desktop_zoom,
            wallpaper::desktop_wallpaper,
            links::desktop_open_link,
            links::desktop_new_window,
            links::desktop_popout_panel,
            preview::desktop_preview_start,
            preview::desktop_preview_stop,
            preview::desktop_preview_status,
            send,
            select_paths,
            desktop_close_window,
            desktop_attention,
            desktop_diagnostics,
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
            dictation::end_dictation,
            dictation::fetch_speech_model
        ]))
        .build(tauri::generate_context!())
        .expect("Unable to open Oh-My-Hermes")
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                window_state::flush(app);
                #[cfg(all(target_os = "macos", target_arch = "aarch64"))]
                {
                    dictation::shutdown();
                    speech::close();
                }
                app.state::<preview::PreviewState>().shutdown();
                app.state::<media_stream::MediaStreamState>().shutdown();
                app.state::<attachments::Selections>().cleanup();
                app.state::<Client>().shutdown();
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

    #[test]
    fn redact_secret_tokens_masks_credentials_and_preserves_normal_logs() {
        let line = "err auth Bearer eyJhbGciOiJIUzI1NiJ9.secret key=sk-proj-1234567890abcdef123456 ok=ghp_abcdefghijkl1234\n";
        let redacted = redact_secret_tokens(line);
        assert!(redacted.contains("Bearer [REDACTED]"));
        assert!(redacted.contains("key=[REDACTED]"));
        assert!(redacted.contains("ok=[REDACTED]"));
        assert!(!redacted.contains("eyJhbGci"));
        assert!(!redacted.contains("1234567890abcdef"));
        assert_eq!(redact_secret_tokens("normal log message\n"), "normal log message\n");
    }
}
