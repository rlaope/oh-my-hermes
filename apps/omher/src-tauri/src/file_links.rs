//! File paths in a terminal's output (BOUNDARY rule 59). The page finds a path in the text it draws and, only for the
//! one under the pointer, asks here whether it is a link ([`probe`]); a Cmd/Ctrl+click on it asks to open it
//! ([`open_link`]), and every check runs again then. What is read is the one path's metadata after following its links
//! (whether it exists, its type, its permission bits) and whether its volume is local, never its contents.
//!
//! Nothing here runs what a path names. A regular file is handed to the system opener, which opens it with the
//! default program for its type; a folder, and any file that could run ([`runs`]: an execute bit, a `.app` bundle,
//! Windows' `PATHEXT`, the extensions in [`RUNS`]), is only shown selected in the file manager. A terminal whose
//! foreground process tree holds a program that reaches another computer or hides what runs inside it ([`ELSEWHERE`])
//! has no file links, since a path there is not one on this computer; neither has one whose tree cannot be read.
use std::path::{Path, PathBuf};

use serde::Serialize;

use crate::sessions::Sessions;

/// Longest path text that can be a link, in characters (macOS's `PATH_MAX` is 1024 bytes).
pub const PATH_MAX: usize = 1024;

/// What a click on a path does: open a regular file with its default program, or only show it selected in the file
/// manager (`folder`: it is a folder; `reveal`: a file that could run).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Act {
    Open,
    Folder,
    Reveal,
}

/// Programs that, in a terminal's foreground tree, mean its output may name paths on another computer, in a container,
/// under another root, or in panes omher cannot see (a terminal multiplexer's client, whose panes' programs are not
/// in this tree). Matched by file name, any case, without `.exe`.
pub const ELSEWHERE: &[&str] = &[
    // remote logins and file transfer
    "ssh", "slogin", "autossh", "sshpass", "mosh", "mosh-client", "et", "etterminal", "telnet", "rlogin", "rsh",
    "plink", "putty", "kitten", "tsh", "sftp", "ftp", "lftp", "session-manager-plugin",
    // containers, virtual machines, other roots
    "docker", "podman", "nerdctl", "kubectl", "oc", "lxc", "incus", "multipass", "vagrant", "wsl", "wslhost",
    "distrobox", "toolbox", "chroot", "nsenter", "systemd-nspawn", "machinectl", "flatpak-spawn", "limactl",
    // terminal multiplexers
    "tmux", "screen", "zellij", "abduco", "dtach", "byobu",
];

/// Extensions of files that run, install, launch or point at something when opened, on some system: such a file is
/// only revealed, on every system (a `.exe` can run under Wine, a `.desktop` file launches, a `.webloc` opens what it
/// names). Lowercase, without the dot. Windows also adds every extension in `PATHEXT`.
pub const RUNS: &[&str] = &[
    // shells and scripts
    "sh", "bash", "zsh", "fish", "csh", "tcsh", "ksh", "command", "tool", "py", "pyw", "pyc", "pyo", "pyz", "rb",
    "pl", "php", "lua", "tcl", "awk", "mjs", "cjs",
    // Windows programs, scripts, installers and shortcuts
    "com", "exe", "bat", "cmd", "vbs", "vbe", "js", "jse", "wsf", "wsh", "msc", "lnk", "url", "scr", "msi", "msp",
    "mst", "reg", "ps1", "psm1", "psd1", "ps1xml", "psc1", "hta", "cpl", "pif", "application", "appref-ms",
    "gadget", "inf", "scf", "settingcontent-ms", "library-ms", "search-ms", "diagcab", "appx", "appxbundle", "msix",
    "msixbundle", "appinstaller", "jar", "jnlp",
    // macOS applications, installers, scripts and pointers
    "app", "pkg", "mpkg", "dmg", "terminal", "workflow", "action", "scpt", "scptd", "applescript", "webloc",
    "inetloc", "fileloc", "prefpane", "saver", "mobileconfig", "kext", "plugin", "osax", "service", "bundle", "xpc",
    "shortcut",
    // Linux launchers and packages
    "desktop", "appimage", "run", "bin", "deb", "rpm", "snap", "flatpakref", "flatpakrepo", "elf",
];

/// Windows' own `PATHEXT` default, used with the variable's value (a trimmed variable does not make `.exe` safe).
const PATHEXT_DEFAULT: &str = ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC";

fn file_name(path: &str) -> &str {
    path.rsplit(['/', '\\']).next().unwrap_or(path)
}

/// Whether a terminal whose foreground tree runs `programs` (executable paths) may name paths that are not on this
/// computer ([`ELSEWHERE`]).
pub fn reaches_elsewhere(programs: &[String]) -> bool {
    programs.iter().any(|p| {
        let name = file_name(p).to_ascii_lowercase();
        let name = name.strip_suffix(".exe").unwrap_or(&name);
        ELSEWHERE.contains(&name)
    })
}

/// Whether a file named `name` could run when opened: `exec_bit` (any execute bit, macOS and Linux), its extension in
/// [`RUNS`], or in `pathext` (Windows' `PATHEXT`, `;`-separated, with or without dots, any case). Trailing dots and
/// spaces are dropped first, as Windows drops them from a name.
pub fn runs(name: &str, exec_bit: bool, pathext: &str) -> bool {
    if exec_bit {
        return true;
    }
    let name = name.trim_end_matches(['.', ' ']).to_ascii_lowercase();
    let Some((stem, ext)) = name.rsplit_once('.') else { return false };
    if stem.is_empty() {
        return false; // a dotfile (`.bashrc`) has no extension
    }
    RUNS.contains(&ext) || pathext.split(';').map(|e| e.trim().trim_start_matches('.').to_ascii_lowercase()).any(|e| !e.is_empty() && e == ext)
}

/// A Windows device name (`CON`, `NUL`, `COM1`, `LPT1`, `CONIN$`, ...), with or without an extension: opening one
/// talks to a device, not a file.
fn device_name(part: &str) -> bool {
    let stem = part.split('.').next().unwrap_or(part).trim_end().to_ascii_uppercase();
    matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$" | "CLOCK$")
        || ((stem.starts_with("COM") || stem.starts_with("LPT")) && stem.len() == 4 && stem.as_bytes()[3].is_ascii_digit())
}

fn drive_path(text: &str) -> bool {
    let b = text.as_bytes();
    b.len() >= 3 && b[0].is_ascii_alphabetic() && b[1] == b':' && (b[2] == b'/' || b[2] == b'\\')
}

/// The path a terminal's text names, before it is looked at: `text` absolute, `~/` (in `home`) or relative to `cwd`
/// (the folder the terminal's shell reported, which must be absolute). `None`: no link. `windows` decides which paths
/// are absolute and refuses a `:` past the drive letter (an alternate data stream) and a device name. Every system
/// refuses an empty text, one longer than [`PATH_MAX`] characters, a control character, and a network path (`\\` or
/// `//` at the start). Nothing is read here.
pub fn resolve(text: &str, cwd: Option<&str>, home: Option<&Path>, windows: bool) -> Option<PathBuf> {
    if text.is_empty() || text.chars().count() > PATH_MAX || text.chars().any(char::is_control) {
        return None;
    }
    if text.starts_with("\\\\") || text.starts_with("//") || (windows && (text.starts_with("\\/") || text.starts_with("/\\"))) {
        return None;
    }
    let absolute = |p: &str| if windows { drive_path(p) } else { p.starts_with('/') };
    let path = if let Some(rest) = text.strip_prefix("~/").or_else(|| if windows { text.strip_prefix("~\\") } else { None }) {
        if rest.is_empty() {
            return None;
        }
        home?.join(rest)
    } else if absolute(text) {
        PathBuf::from(text)
    } else if text.starts_with('~') || text.starts_with('/') || text.starts_with('\\') || drive_path(text) {
        // `~user`, and on the other system's form an absolute path that is not one here
        return None;
    } else {
        let cwd = cwd.filter(|c| absolute(c) && !c.chars().any(char::is_control))?;
        Path::new(cwd).join(text)
    };
    if windows {
        let s = path.to_string_lossy();
        if s.get(2..).is_some_and(|r| r.contains(':')) {
            return None;
        }
        if s.split(['/', '\\']).any(device_name) {
            return None;
        }
    }
    Some(path)
}

/// A Windows path as `canonicalize` gives it (`\\?\C:\x`) in the form programs take (`C:\x`); a verbatim UNC path is
/// left as it is (it is refused before it is opened).
pub fn plain_windows(s: &str) -> &str {
    match s.strip_prefix(r"\\?\") {
        Some(rest) if !rest.starts_with("UNC\\") => rest,
        _ => s,
    }
}

/// Whether `real` lies on a volume of this computer: macOS, the volume is mounted local (`MNT_LOCAL`); Linux, its
/// filesystem is no network one; Windows, it is no UNC path and its drive is not a remote one. `None`: it cannot be
/// told (another system, a failed `statfs`), which is no link.
#[cfg(target_os = "macos")]
fn local_volume(real: &Path) -> Option<bool> {
    use std::os::unix::ffi::OsStrExt;
    let c = std::ffi::CString::new(real.as_os_str().as_bytes()).ok()?;
    let mut st: libc::statfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statfs(c.as_ptr(), &mut st) } != 0 {
        return None;
    }
    Some(st.f_flags & libc::MNT_LOCAL as u32 != 0)
}

/// Linux filesystem types that are network ones (NFS, SMB/CIFS, AFS, Ceph, Coda, NCP, 9P, FUSE: sshfs and rclone are
/// FUSE, and a local FUSE filesystem cannot be told from them).
#[cfg(any(target_os = "linux", test))]
pub const NETWORK_FS: [u32; 10] = [0x6969, 0x517B, 0xFF53_4D42, 0xFE53_4D42, 0x5346_414F, 0x00C3_6400, 0x7375_7245, 0x564C, 0x0102_1997, 0x6573_5546];

#[cfg(target_os = "linux")]
fn local_volume(real: &Path) -> Option<bool> {
    use std::os::unix::ffi::OsStrExt;
    let c = std::ffi::CString::new(real.as_os_str().as_bytes()).ok()?;
    let mut st: libc::statfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statfs(c.as_ptr(), &mut st) } != 0 {
        return None;
    }
    let kind = (st.f_type as u64 & 0xFFFF_FFFF) as u32;
    Some(!NETWORK_FS.contains(&kind))
}

#[cfg(windows)]
fn local_volume(real: &Path) -> Option<bool> {
    #[link(name = "kernel32")]
    extern "system" {
        fn GetDriveTypeW(root: *const u16) -> u32;
    }
    const DRIVE_REMOTE: u32 = 4;
    const DRIVE_NO_ROOT_DIR: u32 = 1;
    let s = real.to_string_lossy();
    let plain = plain_windows(&s);
    if !drive_path(plain) {
        return Some(false); // a UNC path (`\\?\UNC\server\share`, `\\server\share`)
    }
    let root: Vec<u16> = plain[..3].encode_utf16().chain(std::iter::once(0)).collect();
    let kind = unsafe { GetDriveTypeW(root.as_ptr()) };
    if kind == DRIVE_NO_ROOT_DIR {
        return None;
    }
    Some(kind != DRIVE_REMOTE)
}

#[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
fn local_volume(_real: &Path) -> Option<bool> {
    None
}

/// What a click on `path` does, from what this computer says of it now: `None` unless it resolves (links followed) to
/// a regular file or a folder on a local volume.
fn look(path: &Path) -> Option<(PathBuf, Act)> {
    let real = std::fs::canonicalize(path).ok()?;
    let meta = std::fs::metadata(&real).ok()?;
    if !(meta.is_file() || meta.is_dir()) {
        return None; // a device, socket or FIFO
    }
    if local_volume(&real) != Some(true) {
        return None;
    }
    if meta.is_dir() {
        return Some((real, Act::Folder));
    }
    #[cfg(unix)]
    let exec_bit = {
        use std::os::unix::fs::PermissionsExt;
        meta.permissions().mode() & 0o111 != 0
    };
    #[cfg(not(unix))]
    let exec_bit = false;
    let pathext = if cfg!(windows) { format!("{PATHEXT_DEFAULT};{}", std::env::var("PATHEXT").unwrap_or_default()) } else { String::new() };
    let name = real.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    // a file inside an application bundle is part of a program too
    let in_bundle = real.components().any(|c| c.as_os_str().to_string_lossy().to_ascii_lowercase().ends_with(".app"));
    let act = if in_bundle || runs(&name, exec_bit, &pathext) { Act::Reveal } else { Act::Open };
    Some((real, act))
}

/// Path `text` as terminal session `id` printed it, its folder `cwd`: the file and what a click does, or `None`. The
/// session's foreground tree is read first, and nothing is a link while it reaches another computer or cannot be read.
fn decide(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Option<(PathBuf, Act)> {
    let programs = sessions.front_programs(id)?;
    if reaches_elsewhere(&programs) {
        return None;
    }
    let home = crate::user_home().ok();
    let path = resolve(text, cwd, home.as_deref(), cfg!(windows))?;
    look(&path)
}

/// Whether path `text` in terminal session `id` is a link now, and what a click on it would do.
pub fn probe(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Option<Act> {
    decide(sessions, id, text, cwd).map(|(_, act)| act)
}

/// The person's Cmd/Ctrl+click on path `text` in terminal session `id`: every check again, then a regular file is
/// opened with the system's default program for it and anything else is only shown selected in the file manager.
pub fn open_link(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Result<Act, String> {
    let (real, act) = decide(sessions, id, text, cwd).ok_or_else(|| "not a file link".to_string())?;
    // the opener starts a program (`open`, the file's app, Explorer): not while omher quits (session_end.rs)
    crate::session_end::may_start()?;
    match act {
        Act::Open => {
            let s = real.to_string_lossy();
            let target = plain_windows(&s);
            #[cfg(target_os = "linux")]
            {
                crate::appimage::open(target)?;
            }
            #[cfg(not(target_os = "linux"))]
            {
                tauri_plugin_opener::open_path(target, None::<&str>).map_err(|e| e.to_string())?;
            }
        }
        Act::Folder | Act::Reveal => tauri_plugin_opener::reveal_item_in_dir(&real).map_err(|e| e.to_string())?,
    }
    Ok(act)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_path_resolves_against_home_or_the_folder_or_not_at_all() {
        let home = Path::new("/home/you");
        let r = |t: &str, cwd: Option<&str>| resolve(t, cwd, Some(home), false);
        assert_eq!(r("/etc/hosts", None), Some(PathBuf::from("/etc/hosts")));
        assert_eq!(r("~/notes/a b.md", None), Some(PathBuf::from("/home/you/notes/a b.md")));
        assert_eq!(r("src/main.rs", Some("/work/app")), Some(PathBuf::from("/work/app/src/main.rs")));
        assert_eq!(r("../x/y.txt", Some("/work/app")), Some(PathBuf::from("/work/app/../x/y.txt")));
        assert_eq!(r("한글 폴더/시안.png", Some("/work")), Some(PathBuf::from("/work/한글 폴더/시안.png")));
        // no folder, a relative folder, no home: no link
        assert_eq!(r("src/main.rs", None), None);
        assert_eq!(r("src/main.rs", Some("work/app")), None);
        assert_eq!(resolve("~/a.txt", None, None, false), None);
        // `~` alone, `~user`, network and other-system paths, control characters, an empty or too long text
        for bad in ["", "~", "~/", "~root/x", "//server/share/x", "\\\\server\\share\\x", "C:\\Users\\a.txt", "/tmp/a\u{7}b", "/tmp/a\nb"] {
            assert_eq!(r(bad, Some("/work")), None, "{bad:?}");
        }
        let long = format!("/{}", "a".repeat(PATH_MAX));
        assert_eq!(r(&long, None), None);
        let fits = format!("/{}", "a".repeat(PATH_MAX - 1));
        assert!(r(&fits, None).is_some());
    }

    #[test]
    fn windows_paths_refuse_streams_devices_and_unc() {
        let home = Path::new("C:\\Users\\you");
        let w = |t: &str, cwd: Option<&str>| resolve(t, cwd, Some(home), true);
        assert!(w("C:\\Users\\you\\a.txt", None).is_some());
        assert!(w("C:/Users/you/a.txt", None).is_some());
        assert!(w("src\\main.rs", Some("C:\\work")).is_some());
        assert!(w("~\\notes\\a.md", None).is_some());
        for bad in ["C:\\x\\a.txt:evil.exe", "C:\\x\\NUL", "C:\\x\\con.txt", "C:\\x\\COM1.log", "C:\\x\\lpt9", "\\\\server\\share\\a.txt", "\\\\?\\C:\\a.txt", "/tmp/a.txt", "\\x\\a.txt", "nul"] {
            assert_eq!(w(bad, Some("C:\\work")), None, "{bad:?}");
        }
        // a folder that is not a drive path is no folder to resolve against
        assert_eq!(w("a.txt", Some("/work")), None);
        // names that only look like devices are fine
        assert!(w("C:\\x\\console.txt", None).is_some());
        assert!(w("C:\\x\\com10.txt", None).is_some());
        assert_eq!(plain_windows(r"\\?\C:\x\a.txt"), r"C:\x\a.txt");
        assert_eq!(plain_windows(r"\\?\UNC\server\share\a.txt"), r"\\?\UNC\server\share\a.txt");
        assert_eq!(plain_windows("/tmp/a"), "/tmp/a");
    }

    #[test]
    fn anything_that_could_run_is_only_revealed() {
        // an execute bit decides on its own
        assert!(runs("notes.txt", true, ""));
        assert!(runs("build", true, ""));
        for name in ["run.sh", "Open.command", "app.desktop", "tool.py", "setup.EXE", "a.lnk", "b.url", "c.ps1", "d.jar", "Foo.app", "i.msi", "s.scr", "r.reg", "h.hta", "p.cpl", "w.vbs", "x.js", "y.jse", "z.wsf", "go.bat", "go.cmd", "evil.exe.", "evil.exe ", "a.webloc", "b.pkg", "c.AppImage"] {
            assert!(runs(name, false, ""), "{name}");
        }
        // Windows' PATHEXT adds its own, with or without dots
        assert!(runs("tool.xyz", false, ".COM;.EXE;.XYZ"));
        assert!(runs("tool.abc", false, "abc"));
        assert!(!runs("tool.xyz", false, ".COM;.EXE"));
        assert!(runs("setup.exe", false, &format!("{PATHEXT_DEFAULT};")));
        // plain documents open
        for name in ["notes.txt", "report.pdf", "main.rs", "photo.PNG", "index.html", "data.json", "Makefile", ".bashrc", "a.ts", "README"] {
            assert!(!runs(name, false, ""), "{name}");
        }
    }

    #[test]
    fn a_terminal_that_reaches_another_computer_has_no_file_links() {
        let v = |names: &[&str]| names.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        for away in [&["/bin/zsh", "/usr/bin/ssh"][..], &["/opt/homebrew/bin/tmux"], &["C:\\Windows\\System32\\OpenSSH\\SSH.EXE"], &["/usr/local/bin/docker"], &["C:\\Windows\\System32\\wsl.exe"], &["/usr/bin/mosh-client"], &["/usr/bin/kubectl"], &["/usr/bin/screen"]] {
            assert!(reaches_elsewhere(&v(away)), "{away:?}");
        }
        for here in [&["/bin/zsh"][..], &["/bin/zsh", "/usr/bin/cargo", "/usr/bin/rustc"], &["/Users/you/.local/bin/claude"], &["C:\\Windows\\System32\\cmd.exe"], &["/usr/bin/sshd-keygen-like"], &["/usr/bin/git"]] {
            assert!(!reaches_elsewhere(&v(here)), "{here:?}");
        }
    }

    #[cfg(unix)]
    #[test]
    fn only_a_regular_file_or_a_folder_on_this_computer_is_a_link() {
        use std::os::unix::fs::PermissionsExt;
        let d = std::env::temp_dir().join(format!("omher-file-links-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(d.join("sub")).unwrap();
        let doc = d.join("notes.txt");
        std::fs::write(&doc, "x").unwrap();
        let script = d.join("build");
        std::fs::write(&script, "#!/bin/sh\n").unwrap();
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
        let sh = d.join("run.sh");
        std::fs::write(&sh, "echo\n").unwrap();
        std::os::unix::fs::symlink(&doc, d.join("link.txt")).unwrap();
        std::os::unix::fs::symlink(&script, d.join("link-to-build.txt")).unwrap();
        let real = |p: &Path| p.canonicalize().unwrap();
        assert_eq!(look(&doc), Some((real(&doc), Act::Open)));
        assert_eq!(look(&d.join("link.txt")), Some((real(&doc), Act::Open)), "a link is followed");
        assert_eq!(look(&script), Some((real(&script), Act::Reveal)), "an execute bit");
        assert_eq!(look(&d.join("link-to-build.txt")), Some((real(&script), Act::Reveal)), "the target decides, not the link's name");
        assert_eq!(look(&sh), Some((real(&sh), Act::Reveal)), "a script by its extension");
        assert_eq!(look(&d.join("sub")), Some((real(&d.join("sub")), Act::Folder)));
        assert_eq!(look(&d.join("missing.txt")), None);
        assert_eq!(look(Path::new("/dev/null")), None, "a device");
        // a FIFO is no link and is never opened
        let fifo = d.join("pipe");
        let c = std::ffi::CString::new(fifo.to_str().unwrap()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(c.as_ptr(), 0o600) }, 0);
        assert_eq!(look(&fifo), None);
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn network_filesystems_are_listed() {
        // NFS, SMB, CIFS, SMB2 and FUSE (sshfs) among them
        for kind in [0x6969, 0x517B, 0xFF53_4D42, 0xFE53_4D42, 0x6573_5546] {
            assert!(NETWORK_FS.contains(&kind), "{kind:#x}");
        }
        // ext4, btrfs, xfs, tmpfs are local
        for kind in [0xEF53, 0x9123_683E, 0x5846_5342, 0x0102_1994] {
            assert!(!NETWORK_FS.contains(&kind), "{kind:#x}");
        }
    }
}
