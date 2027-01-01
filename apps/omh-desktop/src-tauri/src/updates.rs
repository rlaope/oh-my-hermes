//! Opt-in maintenance of the user's installed CLIs. The renderer supplies no
//! commands, paths, channel, profile, URL, or extra arguments.
pub(super) mod maintenance;
use serde_json::{json, Value};
use std::{
    env,
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{Mutex, MutexGuard},
    thread,
    time::{Duration, Instant},
};
use tauri::{Emitter, Manager};

// Leave room for OMH's package download (900s) and staged re-entry (600s).
const STEP_LIMIT: Duration = Duration::from_secs(30 * 60);
static MAINTENANCE: Mutex<()> = Mutex::new(());

pub(super) fn exclusive() -> Result<MutexGuard<'static, ()>, String> {
    MAINTENANCE
        .try_lock()
        .map_err(|_| "An update or reconnect is already in progress.".into())
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Target {
    Hermes,
    Omh,
    Desktop,
}

impl Target {
    fn name(self) -> &'static str {
        match self {
            Self::Hermes => "hermes",
            Self::Omh => "omh",
            Self::Desktop => "desktop",
        }
    }

    fn args(self) -> &'static [&'static str] {
        match self {
            Self::Hermes => &["update", "--yes", "--no-gateway-restart"],
            Self::Desktop => &["-I", "-B", "-c", maintenance::INSTALL_CODE],
            Self::Omh => &[
                "-I",
                "-B",
                "-X",
                "utf8",
                "-m",
                "omh.cli",
                "update",
                "--yes",
                "--no-restart-gateway",
            ],
        }
    }
}

fn plan(target: &str, confirmed: bool) -> Result<&'static [Target], String> {
    if !confirmed {
        return Err("Confirm the update before continuing.".into());
    }
    match target {
        "hermes" => Ok(&[Target::Hermes]),
        "omh" => Ok(&[Target::Omh]),
        "desktop" => Ok(&[Target::Desktop]),
        "both" => Ok(&[Target::Hermes, Target::Omh]),
        _ => Err("Choose Hermes, OMH, or both.".into()),
    }
}

fn env_path(name: &str) -> Result<Option<PathBuf>, String> {
    let path = env::var_os(name)
        .filter(|v| !v.is_empty())
        .map(PathBuf::from);
    if path.as_ref().is_some_and(|p| !p.is_absolute()) {
        return Err(format!(
            "{name} must be an absolute path. Check your installation."
        ));
    }
    Ok(path)
}

// Match the adapter's packaged launcher and venv layouts. A selected source
// without a launcher must never cause an update of another checkout.
fn hermes_exe(source: &Path) -> Option<PathBuf> {
    #[cfg(windows)]
    for bin in [source.join(".hermes/bin"), source.join("../bin")] {
        let exe = bin.join("hermes.exe");
        if exe.is_file() {
            return Some(exe);
        }
    }
    let launcher = if cfg!(windows) {
        "Scripts/hermes.exe"
    } else {
        "bin/hermes"
    };
    [".hermes", ".venv", "venv"]
        .iter()
        .map(|dir| source.join(dir).join(launcher))
        .find(|p| p.is_file())
}

struct Installation {
    home: PathBuf,
    hermes: Option<PathBuf>,
    python: Option<PathBuf>,
    path: std::ffi::OsString,
    settings: Vec<(&'static str, PathBuf)>,
}

impl Installation {
    fn discover(home: PathBuf) -> Result<Self, String> {
        let default_root = crate::runtime::hermes_root(&home);
        let current = env_path("HERMES_HOME")?.unwrap_or_else(|| default_root.clone());
        let root = current
            .parent()
            .filter(|p| p.ends_with("profiles"))
            .and_then(Path::parent)
            .unwrap_or(&current);
        let source = env_path("HERMES_PYTHON_SRC_ROOT")?;
        let mut bins = crate::runtime::bins(&home);
        #[cfg(unix)]
        bins.extend([
            PathBuf::from("/opt/homebrew/bin"),
            PathBuf::from("/usr/local/bin"),
        ]);
        // Never look up an updater on the project's PATH or in its cwd.
        let python = super::interpreter_from(&home, &bins).ok();
        let hermes = if let Some(dir) = &source {
            hermes_exe(dir)
        } else {
            hermes_exe(&root.join("hermes-agent"))
                .or_else(|| hermes_exe(&default_root.join("hermes-agent")))
                .or_else(|| {
                    let name = if cfg!(windows) {
                        "hermes.exe"
                    } else {
                        "hermes"
                    };
                    bins.iter().map(|dir| dir.join(name)).find(|p| p.is_file())
                })
        };
        let mut settings = vec![("HERMES_HOME", current)];
        if let Some(dir) = source {
            settings.push(("HERMES_PYTHON_SRC_ROOT", dir));
        }
        for key in [
            "OMH_HOME",
            "HERMES_PYTHON",
            "TMPDIR",
            "OMH_VENV_DIR",
            "OMH_BIN_DIR",
            "XDG_DATA_HOME",
            // The updater, guarded restart and adapter must see the same
            // installation-scoped Hermes host obligation.
            "XDG_STATE_HOME",
            "HERMES_GATEWAY_LOCK_DIR",
        ] {
            if let Some(dir) = env_path(key)? {
                settings.push((key, dir));
            }
        }
        bins.push(home.join(".cargo/bin"));
        #[cfg(unix)]
        bins.extend(["/usr/bin", "/bin", "/usr/sbin", "/sbin"].map(PathBuf::from));
        #[cfg(windows)]
        if let Some(root) = env_path("SystemRoot")? {
            bins.push(root.join("System32"));
            settings.push(("SystemRoot", root));
            settings.push(("USERPROFILE", home.clone()));
            for key in ["LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "WINDIR", "COMSPEC"] {
                if let Some(dir) = env_path(key)? {
                    settings.push((key, dir));
                }
            }
            if let Some(base) = env_path("ProgramFiles")? {
                bins.push(base.join("Git/cmd"));
            }
        }
        for key in [
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "no_proxy",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
        ] {
            if let Some(value) = env::var_os(key) {
                let text = value.to_string_lossy();
                if !text.is_empty() && !text.chars().any(char::is_control) {
                    settings.push((key, PathBuf::from(value)));
                }
            }
        }
        let path =
            env::join_paths(bins).map_err(|_| "Check the installation path and try again.")?;
        Ok(Self {
            home,
            hermes,
            python,
            path,
            settings,
        })
    }

    fn command(&self, target: Target) -> Result<Command, String> {
        if target == Target::Desktop && !maintenance::installed_here(&self.home) {
            if !cfg!(target_os = "macos") {
                return Err(
                    "Download the new Desktop build for your platform from omher.app.".into(),
                );
            }
            return Err("Desktop can update itself only from ~/Applications/Oh-My-Hermes.app. Use omh desktop install for a new installation.".into());
        }
        let exe = match target {
            Target::Hermes => self
                .hermes
                .as_ref()
                .ok_or("Hermes launcher not found. Check your Hermes installation.")?,
            Target::Omh | Target::Desktop => self
                .python
                .as_ref()
                .ok_or("OMH interpreter not found. Run OMH setup and retry.")?,
        };
        let mut cmd = self.base(exe);
        // Redirected output can use a legacy Windows code page. -I ignores
        // PYTHONUTF8, so use -X for this process and the env for staged re-entry.
        if target == Target::Omh {
            cmd.env("PYTHONUTF8", "1");
        }
        cmd.args(target.args());
        Ok(cmd)
    }

    fn base(&self, exe: &Path) -> Command {
        let mut cmd = Command::new(exe);
        cmd.current_dir(&self.home)
            .env_clear()
            .envs(self.settings.iter().map(|(key, value)| (*key, value)))
            .env("HOME", &self.home)
            .env("PATH", &self.path)
            .env("GIT_TERMINAL_PROMPT", "0")
            .env("PIP_NO_INPUT", "1")
            .env("NO_COLOR", "1")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            cmd.process_group(0);
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            cmd.creation_flags(0x08000000);
        }
        cmd
    }
}

fn stop_update(child: &mut Child) {
    // The child has not been reaped. Only its private group can be signalled.
    #[cfg(unix)]
    if child.id() > 1 {
        let _ = Command::new("/bin/kill")
            .args(["-KILL", "--", &format!("-{}", child.id())])
            .env_clear()
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    let _ = child.kill();
    let _ = child.wait();
}

/// Hermes writes one small status object atomically. Only forward known
/// stage names. CLI output can contain paths and profile details.
struct Progress(PathBuf);
impl Progress {
    fn start() -> Option<Self> {
        let dir = env::temp_dir().join(format!(
            "omh-progress-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .ok()?
                .as_nanos()
        ));
        let mut builder = std::fs::DirBuilder::new();
        builder.recursive(false);
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        builder.create(&dir).ok()?;
        Some(Self(dir.join("stage.json")))
    }
    fn label(&self) -> Option<String> {
        let metadata = self.0.symlink_metadata().ok()?;
        if !metadata.is_file() || metadata.len() > 2048 {
            return None;
        }
        let data: Value = serde_json::from_slice(&std::fs::read(&self.0).ok()?).ok()?;
        if data["status"] != "running" {
            return None;
        }
        match data["message"].as_str()? {
            phase @ ("Downloading updates"
            | "Updating dependencies"
            | "Updating Python dependencies"
            | "Updating Python dependencies (PM)"
            | "Building the apps"
            | "Updating Node dependencies"
            | "Building the TUI"
            | "Building the web UI"
            | "Building the Webapp"
            | "Building the desktop app"
            | "Packaging the desktop app") => Some(phase.into()),
            "Restarting Hermes services" => Some("Finalizing Hermes update".into()),
            _ => None,
        }
    }
}
impl Drop for Progress {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
        if let Some(parent) = self.0.parent() {
            let _ = std::fs::remove_dir(parent);
        }
    }
}

#[derive(Debug)]
enum Outcome {
    Finished,
    NeedsRepair,
}

fn execute(
    install: &Installation,
    target: Target,
    limit: Duration,
    mut phase: impl FnMut(&str),
) -> Result<Outcome, String> {
    let mut command = install.command(target)?;
    let progress = (target == Target::Hermes).then(Progress::start).flatten();
    if let Some(file) = &progress {
        command
            .env("HERMES_UPDATE_STATUS_FILE", &file.0)
            .env("HERMES_UPDATE_UI_ACTIVE", "1");
    }
    let mut previous = String::new();
    let mut child = command.spawn().map_err(|_| {
        format!(
            "Could not launch {}. Check the installation and executable permissions.",
            target.name()
        )
    })?;
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => return Ok(Outcome::Finished),
            Ok(Some(status)) if target == Target::Omh && status.code() == Some(3) => {
                return Ok(Outcome::NeedsRepair);
            }
            Ok(Some(status)) => {
                let retry = match target {
                    Target::Hermes => "hermes update --no-gateway-restart",
                    Target::Omh => "omh update --no-restart-gateway",
                    Target::Desktop => "omh desktop install after quitting Desktop",
                };
                return Err(format!(
                    "{} update failed ({status}). Run {retry} in Terminal to see details.",
                    target.name()
                ));
            }
            Ok(None) if started.elapsed() < limit => {
                if let Some(label) = progress.as_ref().and_then(Progress::label) {
                    if previous != label {
                        phase(&label);
                        previous = label;
                    }
                }
                thread::sleep(
                    Duration::from_millis(200).min(limit.saturating_sub(started.elapsed())),
                );
            }
            state => {
                stop_update(&mut child);
                let reason = if state.is_err() {
                    "could not be monitored"
                } else {
                    "timed out"
                };
                return Err(format!(
                    "{} update {reason}. Check the installed version in Terminal before retrying.",
                    target.name()
                ));
            }
        }
    }
}

fn run(
    install: &Installation,
    targets: &[Target],
    limit: Duration,
    mut notify: impl FnMut(&str, &str, &str),
) -> Value {
    let mut steps = Vec::new();
    for &target in targets {
        let name = target.name();
        let started = Instant::now();
        notify(name, "running", "");
        let result = execute(install, target, limit, |phase| {
            notify(name, "running", phase)
        });
        let (ok, activated, message) = match result {
            Ok(Outcome::Finished) => (true, true, "Update finished.".into()),
            Ok(Outcome::NeedsRepair) => (false, true, "OMH activated, but a profile needs repair. Run omh doctor and review the affected profiles.".into()),
            Err(reason) => (false, false, reason),
        };
        notify(name, if ok { "done" } else { "failed" }, "");
        steps.push(json!({"target": name, "elapsedSeconds": started.elapsed().as_secs_f64(), "ok": ok, "activated": activated, "message": message}));
        if !ok {
            break;
        }
    }
    json!({"steps": steps})
}

#[tauri::command]
pub async fn desktop_update(
    app: tauri::AppHandle,
    target: String,
    confirmed: bool,
) -> Result<Value, String> {
    let targets = plan(&target, confirmed)?;
    tauri::async_runtime::spawn_blocking(move || {
        let _busy = exclusive()?;
        let install = Installation::discover(
            app.path()
                .home_dir()
                .map_err(|_| "Home folder unavailable.")?,
        )?;
        Ok(run(
            &install,
            targets,
            STEP_LIMIT,
            |target, state, phase| {
                let _ = app.emit_to(
                    "main",
                    "desktop-update",
                    json!({"target": target, "state": state, "phase":phase}),
                );
            },
        ))
    })
    .await
    .map_err(|_| "Update interrupted. Check the installed versions before retrying.")?
}

// The marketplace has no arbitrary URL or browser parameter and never falls
// back to the system default browser when Aside is unavailable.
#[tauri::command]
pub async fn desktop_marketplace() -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        let opened = tauri::async_runtime::spawn_blocking(|| {
            const ASIDE: &str = "/Applications/Aside.app";
            Path::new(ASIDE).is_dir()
                && Command::new("/usr/bin/open")
                    .args(["-a", ASIDE, "https://hermesagent.com/marketplace"])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status()
                    .is_ok_and(|status| status.success())
        })
        .await
        .unwrap_or(false);
        if opened {
            return Ok(());
        }
    }
    Err("Could not open Aside. Visit https://hermesagent.com/marketplace in Aside.".into())
}

#[test]
fn omh_uses_utf8_for_isolated_and_reentered_updates() {
    let install = Installation {
        home: PathBuf::from("home"),
        hermes: None,
        python: Some(PathBuf::from("python")),
        path: Default::default(),
        settings: vec![],
    };
    let cmd = install.command(Target::Omh).unwrap();
    assert!(cmd
        .get_envs()
        .any(|(key, value)| key == "PYTHONUTF8" && value == Some("1".as_ref())));
    assert!(cmd
        .get_args()
        .take_while(|arg| *arg != "-m")
        .collect::<Vec<_>>()
        .windows(2)
        .any(|pair| pair == ["-X", "utf8"]));
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use crate::{detach, Client};
    use std::{fs, os::unix::fs::PermissionsExt};

    struct Fixture(Installation);

    fn write_cli(path: &Path, body: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, format!("#!/bin/sh\nset -eu\n{body}\n")).unwrap();
        fs::set_permissions(path, fs::Permissions::from_mode(0o700)).unwrap();
    }

    impl Fixture {
        fn new() -> Self {
            let tmp = Command::new("/usr/bin/mktemp").arg("-d").output().unwrap();
            assert!(tmp.status.success());
            let home = PathBuf::from(String::from_utf8(tmp.stdout).unwrap().trim_end());
            let source = home.join("A user's Hermes agent");
            let launcher = source.join(".hermes/bin/hermes");
            let python = home.join("omh venv/bin/python");
            for path in [&launcher, &python] {
                write_cli(
                    path,
                    r#"
if read -r line; then exit 9; fi
test "$GIT_TERMINAL_PROMPT" = 0
test "$PIP_NO_INPUT" = 1
test "$PATH" = "/usr/bin:/bin"
printf '%s\n' "$*" >> "$HOME/calls"
"#,
                );
            }
            let hermes = hermes_exe(&source);
            assert_eq!(hermes.as_deref(), Some(launcher.as_path()));
            Self(Installation {
                home,
                hermes,
                python: Some(python),
                path: "/usr/bin:/bin".into(),
                settings: vec![],
            })
        }

        fn run(&self, target: &str) -> (Value, Vec<String>) {
            let mut events = Vec::new();
            let result = run(
                &self.0,
                plan(target, true).unwrap(),
                Duration::from_secs(20),
                |t, state, _| events.push(format!("{t} {state}")),
            );
            (result, events)
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0.home).unwrap();
        }
    }

    #[test]
    fn only_confirmed_fixed_targets_are_allowed_and_maintenance_is_exclusive() {
        for invalid in [
            "",
            "all",
            "HERMes",
            "hermes --force",
            "omh update",
            "both; echo unexpected",
        ] {
            assert!(plan(invalid, true).is_err());
        }
        assert!(plan("both", false).is_err());
        let lock = exclusive().unwrap();
        assert!(exclusive().is_err());
        drop(lock);
        assert!(exclusive().is_ok());
    }

    #[test]
    fn each_target_runs_only_the_selected_clis_in_order_without_gateway_restarts() {
        let hermes = "update --yes --no-gateway-restart\n";
        let omh = "-I -B -X utf8 -m omh.cli update --yes --no-restart-gateway\n";
        for (target, args, labels) in [
            ("hermes", hermes.to_string(), vec!["hermes"]),
            ("omh", omh.to_string(), vec!["omh"]),
            ("both", format!("{hermes}{omh}"), vec!["hermes", "omh"]),
        ] {
            let fixture = Fixture::new();
            let (result, events) = fixture.run(target);
            assert_eq!(
                fs::read_to_string(fixture.0.home.join("calls")).unwrap(),
                args
            );
            assert_eq!(result["steps"].as_array().unwrap().len(), labels.len());
            assert_eq!(events.len(), labels.len() * 2);
            for (i, label) in labels.iter().enumerate() {
                let step = &result["steps"][i];
                assert_eq!(step["target"], *label);
                assert_eq!(step["ok"], true);
                assert_eq!(events[2 * i], format!("{label} running"));
                assert_eq!(events[2 * i + 1], format!("{label} done"));
            }
        }
    }

    #[test]
    fn failure_stops_the_pair_and_never_includes_cli_output() {
        let mut fixture = Fixture::new();
        write_cli(
            fixture.0.hermes.as_ref().unwrap(),
            "echo private-output; echo private-error >&2; exit 12",
        );
        let (result, events) = fixture.run("both");
        assert_eq!(events, ["hermes running", "hermes failed"]);
        assert_eq!(result["steps"][0]["ok"], false);
        assert!(!result.to_string().contains("private-"));
        assert!(!fixture.0.home.join("calls").exists());
        write_cli(fixture.0.python.as_ref().unwrap(), "exit 3");
        let (result, _) = fixture.run("omh");
        assert_eq!(result["steps"][0]["activated"], true);
        assert_eq!(result["steps"][0]["ok"], false);
        assert!(
            result["steps"][0]["message"]
                .as_str()
                .unwrap()
                .contains("omh doctor"),
            "{result}"
        );
        fixture.0.hermes = None;
        assert!(execute(&fixture.0, Target::Hermes, STEP_LIMIT, |_| {})
            .unwrap_err()
            .contains("not found"));
    }

    #[test]
    fn update_deadline_stops_the_private_group_including_helpers() {
        let fixture = Fixture::new();
        write_cli(
            fixture.0.hermes.as_ref().unwrap(),
            "(/bin/sleep 0.7; echo late > \"$HOME/late\") &\nwait",
        );
        let started = Instant::now();
        let err = execute(
            &fixture.0,
            Target::Hermes,
            Duration::from_millis(120),
            |_| {},
        )
        .unwrap_err();
        assert!(err.contains("timed out"));
        assert!(started.elapsed() < Duration::from_secs(2));
        thread::sleep(Duration::from_millis(800));
        assert!(!fixture.0.home.join("late").exists());
    }

    #[test]
    fn gate_rejects_unknown_profiles_and_never_overrides_live_work() {
        let fixture = Fixture::new();
        let launcher = fixture.0.hermes.as_ref().unwrap();
        write_cli(
            launcher,
            r#"
case "$*" in
  "-p default gateway restart --help") echo "--interrupt --detach" ;;
  "-p default gateway restart --detach") echo tried > "$HOME/requested"; exit 1 ;;
  *) echo unexpected > "$HOME/unexpected"; exit 5 ;;
esac
"#,
        );
        assert!(maintenance::gateway_restart(&fixture.0, "--all").is_err());
        assert!(maintenance::gateway_restart(&fixture.0, "default").is_err());
        assert!(fixture.0.home.join("requested").exists());
        assert!(!fixture.0.home.join("unexpected").exists());
        write_cli(
            launcher,
            r#"
case "$*" in
  "-p default gateway restart --help") echo "--interrupt --detach" ;;
  "-p default gateway restart --detach") echo "Refusing to restart the gateway: 1 live session(s) would be interrupted."; exit 1 ;;
  *) exit 5 ;;
esac
"#,
        );
        assert_eq!(
            maintenance::gateway_restart(&fixture.0, "default").unwrap_err(),
            "gateway_busy"
        );
        write_cli(launcher, "echo --detach");
        assert!(maintenance::gateway_restart(&fixture.0, "default")
            .unwrap_err()
            .contains("safe restart"));
    }

    #[test]
    fn private_stage_only_displays_recognized_hermes_messages() {
        let progress = Progress::start().unwrap();
        let path = progress.0.clone();
        for (status, msg, expected) in [
            ("running", "Building the TUI", Some("Building the TUI")),
            ("running", "arbitrary CLI output", None),
            ("finished", "Building the TUI", None),
        ] {
            fs::write(&path, json!({"status":status,"message":msg}).to_string()).unwrap();
            assert_eq!(progress.label().as_deref(), expected);
        }
        drop(progress);
        assert!(!path.parent().unwrap().exists());
        let fixture = Fixture::new();
        assert!(plan("desktop", false).is_err());
        assert!(fixture.0.command(Target::Desktop).is_err());
    }

    #[test]
    fn reconnect_replaces_only_the_private_client_and_releases_failed_launches() {
        let start = || {
            Command::new("/bin/cat")
                .stdin(Stdio::piped())
                .stdout(Stdio::null())
                .spawn()
                .map_err(|e| e.to_string())
        };
        let client = Client::default();
        let mut unrelated = start().unwrap();
        client.restart(start).unwrap();
        let original = client.process.lock().unwrap().as_ref().unwrap().id();
        client.restart(start).unwrap();
        assert_ne!(
            client.process.lock().unwrap().as_ref().unwrap().id(),
            original
        );
        assert!(client
            .restart(|| Err("interpreter unavailable".into()))
            .is_err());
        assert!(client.process.lock().unwrap().is_none());
        assert!(unrelated.try_wait().unwrap().is_none());
        detach(unrelated);
    }
}
