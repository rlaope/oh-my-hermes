//! Follow the installer layouts even when launched from Explorer or a desktop menu.
use std::{
    env,
    path::{Path, PathBuf},
};

pub(super) fn absolute(name: &str) -> Option<PathBuf> {
    env::var_os(name)
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
}

pub(super) fn hermes_root(home: &Path) -> PathBuf {
    if cfg!(windows) {
        absolute("LOCALAPPDATA")
            .unwrap_or_else(|| home.join("AppData/Local"))
            .join("hermes")
    } else {
        home.join(".hermes")
    }
}

pub(super) fn bins(home: &Path) -> Vec<PathBuf> {
    let mut paths = Vec::new();
    paths.extend(absolute("OMH_BIN_DIR"));
    #[cfg(windows)]
    {
        paths.extend(absolute("LOCALAPPDATA").map(|p| p.join("omh/bin")));
        paths.push(hermes_root(home).join("bin"));
    }
    paths.push(home.join(".local/bin"));
    paths
}

pub(super) fn managed_python(home: &Path) -> Option<PathBuf> {
    managed(home, cfg!(windows), absolute, |p| p.is_file())
}

fn managed(
    home: &Path,
    windows: bool,
    get: impl Fn(&str) -> Option<PathBuf>,
    exists: impl Fn(&Path) -> bool,
) -> Option<PathBuf> {
    let initial = get("OMH_VENV_DIR").unwrap_or_else(|| {
        get("XDG_DATA_HOME")
            .or_else(|| windows.then(|| get("LOCALAPPDATA")).flatten())
            .unwrap_or_else(|| home.join(".local/share"))
            .join("omh/venv")
    });
    let python = if windows {
        "Scripts/python.exe"
    } else {
        "bin/python"
    };
    // install.ps1 exposes a .cmd shim. Discover its Python without invoking a shell.
    [initial.parent()?.join("current/venv"), initial]
        .into_iter()
        .map(|venv| venv.join(python))
        .find(|p| exists(p))
}

#[cfg(target_os = "linux")]
pub(super) fn appdir() -> Option<PathBuf> {
    absolute("APPDIR").filter(|p| p.parent().is_some() && absolute("APPIMAGE").is_some())
}

// The AppImage's loaders and GTK libraries belong to the UI only. They can
// break the host Python, CLI tools and default browser on other distributions.
#[cfg(target_os = "linux")]
pub(super) fn host_env(command: &mut std::process::Command) {
    let Some(root) = appdir() else {
        return;
    };
    for (key, value) in env::vars_os() {
        if !env::split_paths(&value).any(|p| p.starts_with(&root)) {
            continue;
        }
        let keep =
            env::split_paths(&value).filter(|p| !p.starts_with(&root) && !p.as_os_str().is_empty());
        match env::join_paths(keep) {
            Ok(v) if !v.is_empty() => command.env(&key, v),
            _ => command.env_remove(&key),
        };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn installer_roots_keep_active_generations_and_legacy_venvs_distinct() {
        let home = Path::new("Person with spaces");
        let local = home.join("AppData/Local");
        let vars = |key: &str| (key == "LOCALAPPDATA").then(|| local.clone());
        let active = local.join("omh/current/venv/Scripts/python.exe");
        assert_eq!(managed(home, true, vars, |_| true), Some(active));
        let old = local.join("omh/venv/Scripts/python.exe");
        assert_eq!(managed(home, true, vars, |p| p == old), Some(old));
        assert_eq!(
            managed(home, false, vars, |_| true),
            Some(home.join(".local/share/omh/current/venv/bin/python"))
        );
        let xdg = |key: &str| {
            (key == "XDG_DATA_HOME")
                .then(|| home.join("data"))
                .or_else(|| vars(key))
        };
        assert_eq!(
            managed(home, true, xdg, |_| true),
            Some(home.join("data/omh/current/venv/Scripts/python.exe"))
        );
        let manual = |key: &str| {
            (key == "OMH_VENV_DIR")
                .then(|| home.join("own"))
                .or_else(|| xdg(key))
        };
        assert_eq!(
            managed(home, false, manual, |p| p == home.join("own/bin/python")),
            Some(home.join("own/bin/python"))
        );
    }
}
