#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod adapter_pipe;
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

use adapter_pipe::Adapter;
use serde_json::Value;
use std::{
    env, fs,
    io::{BufRead, BufReader},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc::Receiver,
        Arc, Mutex, MutexGuard,
    },
    thread,
    time::Duration,
};
use tauri::{Emitter, Manager};
use tauri_plugin_dialog::DialogExt;

// A single, app-owned stdio client. The adapter owns its Hermes attachment.
// Closing stdin lets it detach without ever killing the person's gateway.
#[derive(Default)]
struct Client {
    process: Mutex<Option<Adapter>>,
    generation: Arc<AtomicU64>,
    // Serialize launches with exit, without holding the process lock while reaping.
    exiting: Mutex<bool>,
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
            if let Ok(script) = fs::read_to_string(&entry) {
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
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("OMH could not start. {e}"))?;
    let Some(stdout) = child.stdout.take() else {
        detach(child);
        return Err("Missing adapter output".into());
    };
    let handle = app.clone();
    let pid = child.id();
    let generation = app.state::<Client>().generation.load(Ordering::Acquire);
    let reader = thread::Builder::new()
        .name("desktop-output".into())
        .spawn(move || {
            let client = handle.state::<Client>();
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if client.generation.load(Ordering::Acquire) != generation {
                    break;
                }
                if let Ok(msg) = serde_json::from_str::<Value>(&line) {
                    if msg.is_object() {
                        let _ = handle.emit_to("main", "omh-message", msg);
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
        let _ = app.emit_to("main", "omh-disconnected", ());
        adapter.detach();
    }
}

#[tauri::command]
async fn send(app: tauri::AppHandle, request: Value) -> Result<(), String> {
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
}

#[tauri::command]
fn desktop_close_window(window: tauri::Window) -> Result<(), String> {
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
                app.state::<Client>().shutdown();
            }
        });
}
