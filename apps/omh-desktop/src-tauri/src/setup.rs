//! First-run actions are fixed. Terminal owns installation and interactive
//! sign-in, including all input and output. Discovery never calls this module.
use std::path::{Path, PathBuf};

#[cfg(target_os = "macos")]
use std::{env, fs, io::Write, os::unix::fs::OpenOptionsExt, process::Command};
#[cfg(target_os = "macos")]
use tauri::Manager;

#[cfg(target_os = "macos")]
const INSTALLER: &str = include_str!("../../../../install.sh");

#[cfg(target_os = "macos")]
fn shell_path(path: &Path) -> Result<String, String> {
    let value = path.to_str().ok_or("The installation path is not UTF-8.")?;
    if !path.is_absolute() || value.chars().any(char::is_control) {
        return Err("The installation path must be absolute.".into());
    }
    Ok(format!("'{}'", value.replace('\'', "'\\''")))
}

pub(super) fn profile_home(root: &Path, name: &str) -> Result<PathBuf, String> {
    if name == "default" {
        if root.is_symlink() {
            return Err("Select an existing Hermes profile before starting setup.".into());
        }
        return Ok(root.to_path_buf());
    }
    let profiles = root.join("profiles");
    let path = profiles.join(name);
    if name.is_empty()
        || name.len() > 64
        || name == "omh-tui"
        || !name.as_bytes()[0].is_ascii_alphanumeric()
        || !name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_' || b == b'-')
        || profiles.is_symlink()
        || path.is_symlink()
        || !path.is_dir()
    {
        return Err("Select an existing Hermes profile before starting setup.".into());
    }
    Ok(path)
}

#[cfg(target_os = "macos")]
fn script(home: &Path, root: &Path, mode: &str, profile: &str) -> Result<String, String> {
    let selected = profile_home(root, profile)?;
    let mut body = format!(
        r#"#!/bin/sh
set -eu
/bin/rm -f "$0"
cd "$HOME"
export HERMES_HOME={}
export PATH="$HOME/.local/bin:$HERMES_HOME/hermes-agent/.hermes/bin:$HERMES_HOME/hermes-agent/venv/bin:$HERMES_HOME/hermes-agent/.venv/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
unset HERMES_PROFILE OMH_HOME PYTHONHOME PYTHONPATH VIRTUAL_ENV
profile='{}'
"#,
        shell_path(root)?,
        profile,
    );
    if let Some(store) = env::var_os("OMH_HOME").filter(|p| !p.is_empty()) {
        body.push_str(&format!(
            "export OMH_HOME={}\n",
            shell_path(Path::new(&store))?
        ));
    }
    match mode {
        "install" => {
            // Use the same installer as the release, with the app download
            // disabled. Do not inherit package URLs, setup arguments, or a
            // force-link setting from the interactive login shell.
            body.push_str(&format!(
                r#"selected={}
needs_model=0
if [ ! -f "$selected/config.yaml" ]; then needs_model=1; fi
/usr/bin/env -i HOME="$HOME" PATH="$PATH" TMPDIR="${{TMPDIR:-/tmp}}" HERMES_HOME="$selected" \
  OMH_HOME="${{OMH_HOME:-}}" OMH_WITH_DESKTOP=0 OMH_RUN_SETUP=1 OMH_SETUP_ARGS=--skip-test \
  /bin/sh -s -- omher <<'OMH_DESKTOP_INSTALLER'
{INSTALLER}
OMH_DESKTOP_INSTALLER
if [ "$needs_model" = 1 ]; then
  printf '\nChoose a model in Hermes Agent to finish setting up Oh-My-Hermes Desktop.\n'
  hermes --profile "$profile" setup
fi
"#,
                shell_path(&selected)?,
            ));
        }
        "connect" => {
            let python = super::interpreter(home)?;
            let args = if profile == "default" {
                "setup --skip-test"
            } else {
                "apply --profile \"$profile\""
            };
            body.push_str(&format!(
                "{} -I -B -m omh.cli {args}\n",
                shell_path(&python)?
            ));
        }
        "configure" => body.push_str("hermes --profile \"$profile\" setup\n"),
        _ => return Err("Unknown setup action.".into()),
    }
    body.push_str("printf '\\nReturn to Oh-My-Hermes Desktop and select Check again.\\n'\n");
    Ok(body)
}

#[cfg(target_os = "macos")]
fn open_terminal(body: &str) -> std::io::Result<()> {
    // Use a private, one-use executable document. No Apple Events, arbitrary
    // command interface, or terminal prompts in the webview.
    let nonce = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let path = env::temp_dir().join(format!(
        "Oh-My-Hermes-{}-{nonce}.command",
        std::process::id()
    ));
    let mut file = fs::OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o700)
        .open(&path)?;
    let result = (|| {
        file.write_all(body.as_bytes())?;
        drop(file);
        let opened = Command::new("/usr/bin/open")
            .args(["-a", "/System/Applications/Utilities/Terminal.app"])
            .arg(&path)
            .status()?;
        if !opened.success() {
            return Err(std::io::Error::other("Terminal did not open."));
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(path);
    }
    result
}

#[tauri::command]
pub async fn desktop_setup(
    app: tauri::AppHandle,
    mode: String,
    profile: String,
) -> Result<(), String> {
    #[cfg(target_os = "macos")]
    {
        let home = app.path().home_dir().map_err(|e| e.to_string())?;
        let current = env::var_os("HERMES_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| home.join(".hermes"));
        let root = current
            .parent()
            .filter(|p| p.ends_with("profiles"))
            .and_then(Path::parent)
            .unwrap_or(&current);
        let body = script(&home, root, &mode, &profile)?;
        tauri::async_runtime::spawn_blocking(move || open_terminal(&body))
            .await
            .map_err(|_| "Could not open setup in Terminal.".to_string())?
            .map_err(|e| format!("Could not open setup in Terminal. {e}"))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = (app, mode, profile);
        Err("Guided setup is available on macOS. Install OMH and run omh setup.".into())
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};

    fn sandbox() -> PathBuf {
        let dir = Command::new("/usr/bin/mktemp").arg("-d").output().unwrap();
        assert!(dir.status.success());
        PathBuf::from(String::from_utf8(dir.stdout).unwrap().trim_end())
    }

    #[test]
    fn rejects_unrecognized_actions_and_unregistered_profiles() {
        let root = sandbox();
        fs::create_dir_all(root.join("profiles/work")).unwrap();
        symlink(&root, root.join("profiles/linked")).unwrap();
        assert!(script(&root, &root, "shell", "default").is_err());
        for name in [
            "",
            "unknown",
            "-v",
            "../work",
            "work;echo",
            "work'\n",
            "linked",
            "omh-tui",
        ] {
            assert!(script(&root, &root, "configure", name).is_err());
        }
        let config = script(&root, &root, "configure", "work").unwrap();
        assert!(config.contains("hermes --profile \"$profile\" setup"));
        assert!(!config.contains(INSTALLER));
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn bundled_setup_is_parseable_scoped_and_only_opens_model_setup_for_new_profiles() {
        let home = sandbox();
        let root = home.join("User's Hermes $(false)");
        fs::create_dir_all(root.join("profiles/work")).unwrap();
        let body = script(&home, &root, "install", "work").unwrap();
        let wrapper = home.join("setup.command");
        fs::write(&wrapper, &body).unwrap();
        assert!(Command::new("/bin/sh")
            .arg("-n")
            .arg(&wrapper)
            .status()
            .unwrap()
            .success());

        // Only exercise the wrapper. The official installer is replaced before
        // execution, and a disposable executable records the wizard arguments.
        let dry = body.replace(
            INSTALLER,
            r#"
set -eu
test "$1" = omher
test "$OMH_WITH_DESKTOP" = 0
test "$OMH_SETUP_ARGS" = --skip-test
test "$OMH_RUN_SETUP" = 1
test -z "${OMH_PACKAGE_URL:-}"
printf '%s' "$HERMES_HOME" > "$HOME/target"
"#,
        );
        assert!(!dry.contains(INSTALLER));
        let wizard = home.join(".local/bin/hermes");
        fs::create_dir_all(wizard.parent().unwrap()).unwrap();
        fs::write(
            &wizard,
            "#!/bin/sh\nprintf '%s' \"$*\" > \"$HOME/wizard\"\n",
        )
        .unwrap();
        fs::set_permissions(&wizard, fs::Permissions::from_mode(0o700)).unwrap();
        for configured in [false, true] {
            fs::write(&wrapper, &dry).unwrap();
            if configured {
                fs::write(root.join("profiles/work/config.yaml"), "model: local").unwrap();
                fs::remove_file(home.join("wizard")).unwrap();
            }
            let status = Command::new("/bin/sh")
                .arg(&wrapper)
                .env_clear()
                .env("HOME", &home)
                .env("OMH_PACKAGE_URL", "not-inherited")
                .output()
                .unwrap();
            assert!(
                status.status.success(),
                "{}",
                String::from_utf8_lossy(&status.stderr)
            );
            assert!(!wrapper.exists());
            assert_eq!(
                fs::read_to_string(home.join("target")).unwrap(),
                root.join("profiles/work").to_string_lossy()
            );
            if configured {
                assert!(!home.join("wizard").exists());
            } else {
                assert_eq!(
                    fs::read_to_string(home.join("wizard")).unwrap(),
                    "--profile work setup"
                );
            }
        }
        fs::remove_dir_all(home).unwrap();
    }
}
