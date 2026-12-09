//! Launch at login (BOUNDARY rule 91): pure file-based autostart entry with zero external crates
//! and zero child-process spawns.
//! - macOS:   `~/Library/LaunchAgents/app.omher.desktop.plist`
//! - Linux:   `$XDG_CONFIG_HOME/autostart/omher.desktop` (fallback `~/.config/autostart/omher.desktop`)
//! - Windows: `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\omher.cmd`
//!
//! Every entry launches the current executable with the single fixed flag `--background` so the app
//! starts quietly in the system tray / menu bar. Symlinks on the target directory or entry file are
//! refused; writes go through a sibling temp file + atomic rename (`0600` on Unix).

use std::ffi::OsString;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use serde::Serialize;

/// Fixed launch argument written into every autostart entry so login boot starts in the tray.
pub const BACKGROUND_FLAG: &str = "--background";
#[allow(dead_code)]
pub const MACOS_LABEL: &str = "app.omher.desktop";
#[allow(dead_code)]
pub const MACOS_PLIST_NAME: &str = "app.omher.desktop.plist";
#[allow(dead_code)]
pub const LINUX_DESKTOP_NAME: &str = "omher.desktop";
#[allow(dead_code)]
pub const WINDOWS_STARTUP_NAME: &str = "omher.cmd";

#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct AutostartState {
    pub enabled: bool,
    pub supported: bool,
}

/// Returns true when the app was started with the fixed `--background` flag.
pub fn launched_in_background(args: &[OsString]) -> bool {
    args.iter().skip(1).any(|a| a == BACKGROUND_FLAG)
}

/// Rejects control characters or characters that could inject syntax into the platform's autostart file.
fn validate_exe_str(exe: &str, windows_cmd: bool) -> Result<(), String> {
    if exe.is_empty() || exe.len() > 2048 {
        return Err("executable path is empty or too long".into());
    }
    if exe.chars().any(|c| c.is_control()) {
        return Err("executable path contains control characters".into());
    }
    if windows_cmd && exe.chars().any(|c| matches!(c, '"' | '%' | '&' | '|' | '<' | '>' | '^' | '!')) {
        return Err("executable path contains unsupported cmd characters".into());
    }
    Ok(())
}

#[allow(dead_code)]
pub fn xml_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&apos;"),
            _ => out.push(ch),
        }
    }
    out
}

#[allow(dead_code)]
pub fn render_macos_plist(exe: &str) -> Result<String, String> {
    validate_exe_str(exe, false)?;
    let escaped = xml_escape(exe);
    Ok(format!(
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n\
<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n\
<plist version=\"1.0\">\n\
<dict>\n\
  <key>Label</key>\n\
  <string>{MACOS_LABEL}</string>\n\
  <key>ProgramArguments</key>\n\
  <array>\n\
    <string>{escaped}</string>\n\
    <string>{BACKGROUND_FLAG}</string>\n\
  </array>\n\
  <key>RunAtLoad</key>\n\
  <true/>\n\
  <key>LimitLoadToSessionType</key>\n\
  <string>Aqua</string>\n\
</dict>\n\
</plist>\n"
    ))
}

#[allow(dead_code)]
pub fn render_linux_desktop(exe: &str) -> Result<String, String> {
    validate_exe_str(exe, false)?;
    // FreeDesktop Desktop Entry Spec requires two-layer escaping inside a quoted Exec argument:
    // string-value unescaping runs first (\\ -> \, etc.), followed by Exec argument unescaping (\", \$, \`, \\).
    let mut quoted = String::with_capacity(exe.len() + 2);
    quoted.push('"');
    for ch in exe.chars() {
        match ch {
            '\\' => quoted.push_str("\\\\\\\\"),
            '"' => quoted.push_str("\\\\\""),
            '$' => quoted.push_str("\\\\$"),
            '`' => quoted.push_str("\\\\`"),
            '%' => quoted.push_str("%%"),
            _ => quoted.push(ch),
        }
    }
    quoted.push('"');
    Ok(format!(
        "[Desktop Entry]\n\
Type=Application\n\
Version=1.0\n\
Name=omher\n\
Comment=Oh-My-Hermes desktop client\n\
Exec={quoted} {BACKGROUND_FLAG}\n\
Terminal=false\n\
X-GNOME-Autostart-enabled=true\n"
    ))
}

#[allow(dead_code)]
pub fn render_windows_cmd(exe: &str) -> Result<String, String> {
    validate_exe_str(exe, true)?;
    Ok(format!("@echo off\r\nchcp 65001 >nul\r\nstart \"\" \"{exe}\" {BACKGROUND_FLAG}\r\n"))
}

fn entry_path_for(home: &Path, xdg_config: Option<&Path>, appdata: Option<&Path>) -> Result<PathBuf, String> {
    #[cfg(target_os = "macos")]
    {
        let _ = (xdg_config, appdata);
        Ok(home.join("Library").join("LaunchAgents").join(MACOS_PLIST_NAME))
    }
    #[cfg(target_os = "linux")]
    {
        let _ = appdata;
        let base = xdg_config
            .filter(|p| p.is_absolute())
            .map(Path::to_path_buf)
            .unwrap_or_else(|| home.join(".config"));
        Ok(base.join("autostart").join(LINUX_DESKTOP_NAME))
    }
    #[cfg(windows)]
    {
        let _ = xdg_config;
        let base = appdata
            .filter(|p| p.is_absolute())
            .map(Path::to_path_buf)
            .unwrap_or_else(|| home.join("AppData").join("Roaming"));
        Ok(base
            .join("Microsoft")
            .join("Windows")
            .join("Start Menu")
            .join("Programs")
            .join("Startup")
            .join(WINDOWS_STARTUP_NAME))
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
    {
        let _ = (home, xdg_config, appdata);
        Err("launch at login is not supported on this platform".into())
    }
}

fn render_current_platform(exe: &str) -> Result<String, String> {
    #[cfg(target_os = "macos")]
    {
        render_macos_plist(exe)
    }
    #[cfg(target_os = "linux")]
    {
        render_linux_desktop(exe)
    }
    #[cfg(windows)]
    {
        render_windows_cmd(exe)
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
    {
        let _ = exe;
        Err("launch at login is not supported on this platform".into())
    }
}

/// Ensures `path` (if it exists) is not a symlink; also checks its parent directory.
fn check_no_symlink(path: &Path) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        if let Ok(meta) = fs::symlink_metadata(parent) {
            if meta.file_type().is_symlink() {
                return Err("refusing to touch a symlinked autostart directory".into());
            }
            if !meta.is_dir() {
                return Err("autostart parent path is not a directory".into());
            }
        }
    }
    if let Ok(meta) = fs::symlink_metadata(path) {
        if meta.file_type().is_symlink() {
            return Err("refusing to touch a symlinked autostart entry".into());
        }
        if !meta.is_file() {
            return Err("autostart entry is not a regular file".into());
        }
    }
    Ok(())
}

fn atomic_write_file(path: &Path, content: &[u8]) -> Result<(), String> {
    check_no_symlink(path)?;
    let parent = path.parent().ok_or_else(|| "invalid autostart path".to_string())?;
    fs::create_dir_all(parent).map_err(|e| format!("could not create autostart folder: {e}"))?;
    check_no_symlink(path)?;

    let mut rand_bytes = [0u8; 8];
    getrandom::fill(&mut rand_bytes).map_err(|e| format!("could not generate random temp suffix: {e}"))?;
    let suffix: String = rand_bytes.iter().map(|b| format!("{b:02x}")).collect();
    let tmp = parent.join(format!(".omher-autostart-{suffix}.tmp"));

    let mut opts = fs::OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let write_res = (|| -> Result<(), String> {
        let mut f = opts.open(&tmp).map_err(|e| format!("could not stage autostart file: {e}"))?;
        f.write_all(content).map_err(|e| format!("could not write autostart file: {e}"))?;
        f.sync_all().map_err(|e| format!("could not flush autostart file: {e}"))?;
        Ok(())
    })();
    if let Err(e) = write_res {
        let _ = fs::remove_file(&tmp);
        return Err(e);
    }
    if let Err(e) = fs::rename(&tmp, path) {
        let _ = fs::remove_file(&tmp);
        return Err(format!("could not install autostart entry: {e}"));
    }
    Ok(())
}

fn remove_entry(path: &Path) -> Result<(), String> {
    check_no_symlink(path)?;
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("could not remove autostart entry: {e}")),
    }
}

pub fn get_state_in(home: &Path, xdg_config: Option<&Path>, appdata: Option<&Path>) -> AutostartState {
    let Ok(path) = entry_path_for(home, xdg_config, appdata) else {
        return AutostartState { enabled: false, supported: false };
    };
    let enabled = check_no_symlink(&path).is_ok()
        && fs::symlink_metadata(&path)
            .map(|m| !m.file_type().is_symlink() && m.is_file())
            .unwrap_or(false);
    AutostartState { enabled, supported: true }
}

pub fn set_state_in(
    home: &Path,
    xdg_config: Option<&Path>,
    appdata: Option<&Path>,
    exe: Option<&Path>,
    enabled: bool,
) -> Result<AutostartState, String> {
    let path = entry_path_for(home, xdg_config, appdata)?;
    if enabled {
        let exe_path = exe.ok_or_else(|| "could not locate omher executable".to_string())?;
        let exe_str = exe_path
            .to_str()
            .ok_or_else(|| "executable path is not valid UTF-8".to_string())?;
        let payload = render_current_platform(exe_str)?;
        atomic_write_file(&path, payload.as_bytes())?;
    } else {
        remove_entry(&path)?;
    }
    Ok(get_state_in(home, xdg_config, appdata))
}

fn resolve_launch_exe() -> Result<PathBuf, String> {
    #[cfg(target_os = "linux")]
    if crate::appimage::in_appimage() {
        if let Some(p) = std::env::var_os("APPIMAGE")
            .map(PathBuf::from)
            .filter(|p| p.is_absolute() && !p.as_os_str().is_empty())
        {
            return Ok(p);
        }
    }
    std::env::current_exe().map_err(|e| format!("could not locate omher executable: {e}"))
}

fn env_paths(home: &Path) -> (Option<PathBuf>, Option<PathBuf>) {
    let xdg = std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from);
    let appdata = std::env::var_os("APPDATA").map(PathBuf::from);
    let _ = home;
    (xdg, appdata)
}

/// Current Launch-at-Login state for this user.
pub fn get_state(home: &Path) -> AutostartState {
    let (xdg, appdata) = env_paths(home);
    get_state_in(home, xdg.as_deref(), appdata.as_deref())
}

/// Enable or disable Launch at Login for the current executable.
pub fn set_state(home: &Path, enabled: bool) -> Result<AutostartState, String> {
    let (xdg, appdata) = env_paths(home);
    if enabled {
        let exe = resolve_launch_exe()?;
        set_state_in(home, xdg.as_deref(), appdata.as_deref(), Some(&exe), true)
    } else {
        set_state_in(home, xdg.as_deref(), appdata.as_deref(), None, false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_home(tag: &str) -> PathBuf {
        let mut r = [0u8; 6];
        getrandom::fill(&mut r).unwrap();
        let hex: String = r.iter().map(|b| format!("{b:02x}")).collect();
        let dir = std::env::temp_dir().join(format!("omher-autostart-{tag}-{hex}"));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn launched_in_background_checks_exact_flag_after_argv0() {
        assert!(!launched_in_background(&[OsString::from("omher")]));
        assert!(!launched_in_background(&[OsString::from("--background")]));
        assert!(launched_in_background(&[OsString::from("omher"), OsString::from("--background")]));
        assert!(!launched_in_background(&[OsString::from("omher"), OsString::from("--background=1")]));
    }

    #[test]
    fn renders_all_three_platforms_with_escaping_and_validation() {
        let plist = render_macos_plist("/Applications/omher & Co.app/Contents/MacOS/omher").unwrap();
        assert!(plist.contains("<string>app.omher.desktop</string>"));
        assert!(plist.contains("/Applications/omher &amp; Co.app/Contents/MacOS/omher"));
        assert!(plist.contains("<string>--background</string>"));

        let desktop = render_linux_desktop(r#"/opt/omher/bin/omher$1\"`%"#).unwrap();
        // $ -> \\$, \ -> \\\\, " -> \\", ` -> \\`, % -> %%  (so \" -> \\\\\\")
        assert!(desktop.contains(r#"Exec="/opt/omher/bin/omher\\$1\\\\\\"\\`%%" --background"#));

        let cmd = render_windows_cmd(r"C:\Users\사용자\AppData\Local\omher\omher.exe").unwrap();
        assert!(cmd.contains("chcp 65001 >nul\r\n"));
        assert!(cmd.contains("start \"\" \"C:\\Users\\사용자\\AppData\\Local\\omher\\omher.exe\" --background"));

        assert!(render_macos_plist("/bad\npath").is_err());
        assert!(render_windows_cmd(r"C:\bad&calc.exe").is_err());
        assert!(render_windows_cmd(r"C:\bad%TEMP%\omher.exe").is_err());
    }

    #[test]
    fn enable_disable_roundtrip_and_idempotency() {
        let home = temp_home("roundtrip");
        let exe = home.join("omher");
        assert!(!get_state_in(&home, None, None).enabled);

        let on = set_state_in(&home, None, None, Some(&exe), true).unwrap();
        assert!(on.supported);
        assert!(on.enabled);

        let path = entry_path_for(&home, None, None).unwrap();
        assert!(path.is_file());
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = fs::symlink_metadata(&path).unwrap().permissions().mode() & 0o777;
            assert_eq!(mode, 0o600);
        }
        let body = fs::read_to_string(&path).unwrap();
        assert!(body.contains(BACKGROUND_FLAG));

        // Disabling needs no exe path and removes the entry cleanly
        let off = set_state_in(&home, None, None, None, false).unwrap();
        assert!(!off.enabled);
        assert!(!path.exists());

        // Disabling again when already absent succeeds cleanly
        let off2 = set_state_in(&home, None, None, None, false).unwrap();
        assert!(!off2.enabled);

        // Relative XDG / APPDATA values fall back cleanly to home
        let rel = PathBuf::from("relative/config");
        assert!(!get_state_in(&home, Some(&rel), Some(&rel)).enabled);

        let _ = fs::remove_dir_all(&home);
    }

    #[cfg(unix)]
    #[test]
    fn refuses_symlinked_autostart_entry_and_parent_dir() {
        use std::os::unix::fs::symlink;
        let home = temp_home("symlink");
        let path = entry_path_for(&home, None, None).unwrap();
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        let victim = home.join("victim.txt");
        fs::write(&victim, "keep").unwrap();
        symlink(&victim, &path).unwrap();

        assert!(!get_state_in(&home, None, None).enabled);
        assert!(set_state_in(&home, None, None, Some(&home.join("omher")), true).is_err());
        assert!(set_state_in(&home, None, None, None, false).is_err());
        assert_eq!(fs::read_to_string(&victim).unwrap(), "keep");

        // Also test symlinked parent directory
        let home2 = temp_home("symlink-parent");
        let path2 = entry_path_for(&home2, None, None).unwrap();
        let parent2 = path2.parent().unwrap();
        fs::create_dir_all(parent2.parent().unwrap()).unwrap();
        let real_dir = home2.join("real-target");
        fs::create_dir_all(&real_dir).unwrap();
        let existing_file = real_dir.join(path2.file_name().unwrap());
        fs::write(&existing_file, "existing").unwrap();
        symlink(&real_dir, parent2).unwrap();

        assert!(!get_state_in(&home2, None, None).enabled);
        assert!(set_state_in(&home2, None, None, Some(&home2.join("omher")), true).is_err());
        assert!(set_state_in(&home2, None, None, None, false).is_err());
        assert_eq!(fs::read_to_string(&existing_file).unwrap(), "existing");

        let _ = fs::remove_dir_all(&home);
        let _ = fs::remove_dir_all(&home2);
    }
}
