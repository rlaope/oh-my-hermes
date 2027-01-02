//! Only fixed resources and locally discovered launchers run here.
use super::{exclusive, stop_update, Installation};
use serde_json::{json, Value};
use std::{
    env,
    io::Read,
    path::Path,
    process::{Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};
use tauri::Manager;

static CHECK: Mutex<()> = Mutex::new(());
const DESKTOP_VERSION: &str = env!("CARGO_PKG_VERSION");
const CHECK_CODE: &str = concat!(
    include_str!("../../../adapter/update_check.py"),
    "\n",
    include_str!("../../../adapter/desktop_runtime.py"),
    r#"
import json, os, sys
from pathlib import Path
hh = Path(os.environ.get("HERMES_HOME", Path.home()/".hermes"))
oh = Path(os.environ.get("OMH_HOME", Path.home()/".omh"))
print(json.dumps(check_updates(hh, oh, json.loads(sys.argv[1]), refresh=sys.argv[2] == 'yes')))
"#
);

// Existing installations can update Desktop even when their installed OMH
// predates the desktop install command. No source path is supplied by the UI.
pub(super) const INSTALL_CODE: &str = concat!(
    include_str!("../../../../../src/install/desktop_app.py"),
    "\ninstall(allow_running=True)\n"
);

pub(super) fn installed_here(home: &Path) -> bool {
    cfg!(target_os = "macos")
        && env::current_exe().ok().is_some_and(|exe| {
            exe == home.join("Applications/Oh-My-Hermes.app/Contents/MacOS/omh-desktop")
        })
}

// Keep a hung DNS lookup or launcher off the renderer. Only used for
// read-only checks. Bound stdout as well as wall time.
fn probe(mut cmd: Command, timeout: Duration) -> Result<Vec<u8>, String> {
    let mut child = cmd
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|_| "Could not start the version check.")?;
    let stdout = child
        .stdout
        .take()
        .ok_or("Version check output unavailable.")?;
    let (tx, rx) = std::sync::mpsc::channel();
    thread::spawn(move || {
        let mut out = Vec::new();
        if stdout.take(65537).read_to_end(&mut out).is_ok() && out.len() <= 65536 {
            let _ = tx.send(out);
        }
    });
    let start = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(s)) if s.success() => {
                return rx
                    .recv_timeout(Duration::from_millis(500))
                    .map_err(|_| "Missing or invalid version check output.".into())
            }
            Ok(Some(_)) => {
                return Err("The check failed. Verify the installed tools and try again.".into())
            }
            Ok(None) if start.elapsed() < timeout => thread::sleep(Duration::from_millis(50)),
            _ => {
                stop_update(&mut child);
                return Err("The check timed out. Try again later.".into());
            }
        }
    }
}

fn version(value: &Value) -> &str {
    value
        .as_str()
        .filter(|v| {
            v.len() <= 64
                && v.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b".+-_".contains(&b))
        })
        .unwrap_or_default()
}

fn check(install: &Installation, versions: &Value, refresh: bool) -> Result<Value, String> {
    let mut cmd = install.base(install.python.as_deref().ok_or("OMH is not installed.")?);
    let requested = json!({"hermes": version(&versions["hermes"]), "omh": version(&versions["omh"]), "desktop": DESKTOP_VERSION});
    cmd.args([
        "-I",
        "-B",
        "-c",
        CHECK_CODE,
        &requested.to_string(),
        if refresh { "yes" } else { "no" },
    ]);
    for key in [
        "OMH_DESKTOP_UPDATE_CHECK",
        "OMH_TUI_UPDATE_CHECK",
        "OMH_UPDATE_CHECK",
    ] {
        if let Some(value) = env::var_os(key) {
            cmd.env(key, value);
        }
    }
    let data = probe(cmd, Duration::from_secs(22))?;
    let record: Value =
        serde_json::from_slice(&data).map_err(|_| "Invalid version check response.")?;
    let mut result = json!({"currentDesktop":DESKTOP_VERSION, "canUpdateDesktop":installed_here(&install.home),
        "unavailable":[], "disabled":record["disabled"]==true});
    for name in ["hermes", "omh", "desktop"] {
        result[name] = json!(version(&record[name]));
        if !record[name].is_string()
            || record["unavailable"]
                .as_array()
                .is_some_and(|list| list.iter().any(|k| k == name))
        {
            result["unavailable"]
                .as_array_mut()
                .unwrap()
                .push(json!(name));
        }
    }
    Ok(result)
}

#[tauri::command]
pub async fn desktop_check_updates(
    app: tauri::AppHandle,
    versions: Value,
    refresh: bool,
) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let _checking = CHECK
            .try_lock()
            .map_err(|_| "Another version check is in progress.")?;
        let install = Installation::discover(
            app.path()
                .home_dir()
                .map_err(|_| "Home folder unavailable.")?,
        )?;
        check(&install, &versions, refresh)
    })
    .await
    .map_err(|_| "Could not complete the version check.")?
}

fn restart_plan(scope: &str, confirmed: bool) -> Result<(bool, bool), String> {
    if !confirmed {
        return Err("Confirm before restarting.".into());
    }
    match scope {
        "app" => Ok((true, false)),
        "gateway" => Ok((false, true)),
        "both" => Ok((true, true)),
        _ => Err("Select Desktop, gateway or both.".into()),
    }
}

pub(super) fn gateway_restart(install: &Installation, profile: &str) -> Result<(), String> {
    let base = install
        .settings
        .iter()
        .find(|(name, _)| *name == "HERMES_HOME")
        .map(|(_, dir)| dir.clone())
        .unwrap_or_else(|| install.home.join(".hermes"));
    let root = base
        .parent()
        .filter(|dir| dir.ends_with("profiles"))
        .and_then(Path::parent)
        .unwrap_or(&base);
    let here = crate::setup::profile_home(root, profile)?;
    let exe = install
        .hermes
        .as_deref()
        .ok_or("Hermes launcher not found.")?;
    let command = || {
        let mut cmd = install.base(exe);
        cmd.env("HERMES_HOME", &here)
            .args(["-p", profile, "gateway", "restart"]);
        cmd
    };
    // Require a Hermes version with the live-work refusal on a non-interactive restart.
    let mut help = command();
    help.arg("--help");
    let help = probe(help, Duration::from_secs(20))?;
    let flags = String::from_utf8_lossy(&help);
    if !flags.contains("--interrupt") || !flags.contains("--detach") {
        return Err(
            "This Hermes version cannot confirm a safe restart. Update Hermes first.".into(),
        );
    }
    // Never add --yes, --force, --interrupt, or --all. A busy host
    // refuses non-interactively and Desktop stays open.
    let mut child = command()
        .arg("--detach")
        .stdout(Stdio::piped())
        .spawn()
        .map_err(|_| "Hermes could not start the gateway restart.")?;
    // Only an explicit live-work refusal is retryable. Drain the stream so
    // large session lists cannot block Hermes. No session text leaves this thread.
    let stdout = child
        .stdout
        .take()
        .ok_or("Missing gateway restart result.")?;
    let (tx, rx) = std::sync::mpsc::channel();
    thread::spawn(move || {
        let mut reader = stdout.take(8192);
        let mut prefix = Vec::new();
        if reader.read_to_end(&mut prefix).is_ok() {
            let busy = String::from_utf8_lossy(&prefix).lines().any(|line| {
                line.contains("Refusing to restart the gateway:")
                    && line.contains("live session(s) would be interrupted.")
            });
            let _ = tx.send(busy);
        }
        let _ = std::io::copy(&mut reader.into_inner(), &mut std::io::sink());
    });
    let start = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success()=>return Ok(()),
            Ok(Some(status)) if status.code() == Some(1)
                && rx.recv_timeout(Duration::from_millis(500)) == Ok(true) => {
                    return Err("gateway_busy".into())
                }
            Ok(Some(_))=>return Err("Hermes declined or failed the restart. Check for running work across profiles and try again when idle. Desktop is still open.".into()),
            Ok(None) if start.elapsed()<Duration::from_secs(100)=>thread::sleep(Duration::from_millis(150)),
            _=>{
                // A service manager can still be draining. Never kill a restart in flight.
                thread::spawn(move || {let _=child.wait();});
                return Err("Hermes has not confirmed the restart. Check gateway status before trying again. Desktop is still open.".into());
            }
        }
    }
}

#[tauri::command]
pub async fn desktop_restart(
    app: tauri::AppHandle,
    confirmed: bool,
    scope: String,
    profile: String,
) -> Result<Value, String> {
    let (desktop, gateway) = restart_plan(&scope, confirmed)?;
    tauri::async_runtime::spawn_blocking(move || {
        let _busy=exclusive()?;
        if gateway {
            let install=Installation::discover(app.path().home_dir().map_err(|_|"Home folder unavailable.")?)?;
            match gateway_restart(&install, &profile) {
                Err(reason) if reason == "gateway_busy" => return Ok(json!({"ok":false,"busy":true})),
                result => result?,
            }
        }
        if desktop {app.request_restart();}
        Ok(json!({"ok":true,"message":if desktop {"Restarting Desktop…"} else {"Hermes accepted the gateway restart."}}))
    }).await.map_err(|_|"Restart interrupted. Check gateway status before retrying.")?
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn restart_requires_consent_and_an_exact_target() {
        assert!(restart_plan("app", false).is_err());
        assert!(restart_plan("gateway --yes", true).is_err());
        assert_eq!(restart_plan("app", true).unwrap(), (true, false));
        assert_eq!(restart_plan("gateway", true).unwrap(), (false, true));
        assert_eq!(restart_plan("both", true).unwrap(), (true, true));
    }
}
