//! File paths in a terminal's output (BOUNDARY rule 60). The page finds a path in the text it draws and, only for the
//! one under the pointer, asks here whether it is a link ([`probe`]); a Cmd/Ctrl+click on it asks to open it
//! ([`open_link`]), and every check runs again then. What is read is the one path's metadata after following its links
//! (whether it exists, its type, its permission bits) and whether its volume is local, never its contents.
//!
//! Nothing here runs what a path names. A regular file is handed to the system opener, which opens it with the
//! default program for its type, only when [`opens`] says so: its extension is on the allow-list [`OPENS`] (shown or
//! edited, never run, on every system), it has no execute bit, it is not inside a `.app` bundle, (macOS, Linux)
//! [`trusted`] holds and (Linux) a desktop environment types files by name ([`desktop_opener`]). Everything else, a folder, no extension and an unknown one included, is only shown selected in
//! the file manager. A terminal whose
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
    "plink", "putty", "kitten", "tsh", "sftp", "ftp", "lftp", "session-manager-plugin", "fly", "flyctl", "heroku",
    // network and serial connections
    "nc", "ncat", "netcat", "socat", "picocom", "minicom", "cu",
    // containers, virtual machines, other roots
    "docker", "podman", "nerdctl", "kubectl", "oc", "lxc", "incus", "multipass", "vagrant", "wsl", "wslhost",
    "distrobox", "toolbox", "chroot", "nsenter", "systemd-nspawn", "machinectl", "flatpak-spawn", "limactl", "lima",
    "orb", "k9s", "virsh", "bwrap", "firejail", "unshare", "proot",
    // terminal multiplexers
    "tmux", "screen", "zellij", "abduco", "dtach", "byobu",
];

/// Extensions of the only files a click opens with their default program: on every system that program shows or edits
/// them and never runs them. Lowercase, without the dot. Any other file is only revealed: no extension (Linux types it
/// by its content), an unknown extension, a script (`js`, `py`, `sh`, `ps1`, ...), a web page or `svg` (the browser
/// runs its script), `jsx` (Adobe's ExtendScript runs it), `m` (Octave on Linux runs a file it is given), an Office
/// document, an archive, a disk image, a shortcut.
pub const OPENS: &[&str] = &[
    // plain text and data
    "txt", "md", "markdown", "rst", "log", "json", "jsonl", "yaml", "yml", "toml", "ini", "cfg", "conf", "csv", "tsv",
    "lock", "diff", "patch",
    // source that no system runs by a double click
    "rs", "go", "c", "h", "cc", "cpp", "hpp", "java", "kt", "swift", "mm", "cs", "ts", "tsx", "css", "scss",
    "sass", "less", "sql", "graphql", "proto", "vue", "svelte",
    // pictures and PDF
    "png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "tif", "tiff", "heic", "avif", "pdf",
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

/// Whether a click may open a file named `name` with its default program: its extension is on [`OPENS`], it has no
/// execute bit (`exec_bit`, macOS and Linux), and its extension is not in `pathext` (Windows' `PATHEXT`,
/// `;`-separated, with or without dots, any case). Only `windows` drops trailing dots and spaces from a name, as
/// Windows itself does; elsewhere `notes.txt.` is another name, which no `*.txt` rule types, so it is never opened.
/// No extension, a dotfile (`.bashrc`) and an unknown extension are never opened.
pub fn opens(name: &str, exec_bit: bool, pathext: &str, windows: bool) -> bool {
    if exec_bit {
        return false;
    }
    let name = if windows { name.trim_end_matches(['.', ' ']) } else { name }.to_ascii_lowercase();
    let Some((stem, ext)) = name.rsplit_once('.') else { return false };
    if stem.is_empty() || !OPENS.contains(&ext) {
        return false;
    }
    !pathext.split(';').map(|e| e.trim().trim_start_matches('.').to_ascii_lowercase()).any(|e| e == ext)
}

/// Linux: whether the system opener types a file by its name. `xdg-open` does so only inside a desktop environment
/// (`XDG_CURRENT_DESKTOP` set and not empty, as `desktop`); without one it picks a program by the file's content, which
/// the allow-list cannot bind, so nothing is opened there. Other systems always type by name.
pub fn desktop_opener(linux: bool, desktop: Option<&str>) -> bool {
    !linux || desktop.is_some_and(|d| !d.trim().is_empty())
}

/// The folder a file is in, as [`trusted`] reads it.
#[derive(Debug, Clone, Copy)]
pub struct Folder {
    pub uid: u32,
    pub gid: u32,
    pub mode: u32,
}

/// macOS and Linux: whether `me` (primary group `my_gid`) may open a file owned by `owner` in `folder`. The file and
/// the folder belong to `me` or root; nobody else may write the folder: never others (sticky or not), and its group
/// only when that group is `my_gid` and `private` says it is `me`'s own ([`own_group`]: Ubuntu's and Fedora's group per
/// user, whose folders are 0775). `private` is asked only then. The folders above are not looked at.
pub fn trusted(owner: u32, folder: Folder, me: u32, my_gid: u32, private: impl FnOnce() -> bool) -> bool {
    let ours = |uid: u32| uid == me || uid == 0;
    if !ours(owner) || !ours(folder.uid) || folder.mode & 0o002 != 0 {
        return false;
    }
    folder.mode & 0o020 == 0 || (folder.gid == my_gid && private())
}

/// Whether group `group` (its name and member list `members`) is user `me`'s own: named after the user, as Ubuntu and
/// Fedora name each user's private group, and listing no member but `me`. The member list holds only supplementary
/// members, never the accounts whose primary group it is, so a shared primary group (openSUSE's `users`, one group for
/// a whole site) also lists no one: its name is what tells it apart.
pub fn own_group(group: &str, members: &[String], me: &str) -> bool {
    !me.is_empty() && group == me && members.iter().all(|m| m == me)
}

/// Group `gid`'s name and member list and this user's name (`getgrgid_r`, `getpwuid_r`): whether the group is this
/// user's own ([`own_group`]).
/// A lookup that fails is no.
#[cfg(unix)]
pub(crate) fn private_group(gid: u32, me: u32) -> bool {
    use std::ffi::CStr;
    let mut buf = vec![0 as libc::c_char; 64 * 1024];
    let mut grp: libc::group = unsafe { std::mem::zeroed() };
    let mut found: *mut libc::group = std::ptr::null_mut();
    if unsafe { libc::getgrgid_r(gid as libc::gid_t, &mut grp, buf.as_mut_ptr(), buf.len(), &mut found) } != 0 || found.is_null() {
        return false;
    }
    let group = unsafe { CStr::from_ptr(grp.gr_name) }.to_string_lossy().into_owned();
    let mut members = Vec::new();
    let mut at = grp.gr_mem;
    while !at.is_null() && !unsafe { *at }.is_null() {
        members.push(unsafe { CStr::from_ptr(*at) }.to_string_lossy().into_owned());
        at = unsafe { at.add(1) };
    }
    let mut pbuf = vec![0 as libc::c_char; 64 * 1024];
    let mut pw: libc::passwd = unsafe { std::mem::zeroed() };
    let mut pfound: *mut libc::passwd = std::ptr::null_mut();
    if unsafe { libc::getpwuid_r(me as libc::uid_t, &mut pw, pbuf.as_mut_ptr(), pbuf.len(), &mut pfound) } != 0 || pfound.is_null() {
        return false;
    }
    let name = unsafe { CStr::from_ptr(pw.pw_name) }.to_string_lossy().into_owned();
    own_group(&group, &members, &name)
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
pub(crate) fn local_volume(real: &Path) -> Option<bool> {
    use std::os::unix::ffi::OsStrExt;
    let c = std::ffi::CString::new(real.as_os_str().as_bytes()).ok()?;
    let mut st: libc::statfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statfs(c.as_ptr(), &mut st) } != 0 {
        return None;
    }
    Some(st.f_flags & libc::MNT_LOCAL as u32 != 0)
}

/// Linux filesystem types that are network or cluster ones (NFS, SMB/CIFS, AFS, kAFS, Ceph, Coda, NCP, 9P, Lustre,
/// GFS2, FUSE: sshfs and rclone are FUSE, and a local FUSE filesystem cannot be told from them).
#[cfg(any(target_os = "linux", test))]
pub const NETWORK_FS: &[u32] = &[
    0x6969, 0x517B, 0xFF53_4D42, 0xFE53_4D42, 0x5346_414F, 0x00C3_6400, 0x7375_7245, 0x564C, 0x0102_1997, 0x6573_5546,
    // kAFS, Lustre, GFS2
    0x6B41_4653, 0x0BD0_0BD0, 0x0116_1970,
];

#[cfg(target_os = "linux")]
pub(crate) fn local_volume(real: &Path) -> Option<bool> {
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
pub(crate) fn local_volume(real: &Path) -> Option<bool> {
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
pub(crate) fn local_volume(_real: &Path) -> Option<bool> {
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
    let (exec_bit, safe) = {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let (me, my_gid) = unsafe { (libc::getuid(), libc::getgid()) };
        let folder = real.parent().and_then(|p| std::fs::metadata(p).ok());
        let safe = folder.is_some_and(|f| trusted(meta.uid(), Folder { uid: f.uid(), gid: f.gid(), mode: f.mode() }, me, my_gid, || private_group(f.gid(), me)));
        (meta.permissions().mode() & 0o111 != 0, safe)
    };
    #[cfg(not(unix))]
    let (exec_bit, safe) = (false, true);
    let pathext = if cfg!(windows) { format!("{PATHEXT_DEFAULT};{}", std::env::var("PATHEXT").unwrap_or_default()) } else { String::new() };
    let name = real.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    // a file inside an application bundle is part of a program too
    let in_bundle = real.components().any(|c| c.as_os_str().to_string_lossy().to_ascii_lowercase().ends_with(".app"));
    let desktop = desktop_opener(cfg!(target_os = "linux"), std::env::var("XDG_CURRENT_DESKTOP").ok().as_deref());
    // a remote web server runs headless with no desktop session; a phone there may only download the file
    let desktop = desktop || crate::remote_web::is_on();
    let act = if !in_bundle && safe && desktop && opens(&name, exec_bit, &pathext, cfg!(windows)) { Act::Open } else { Act::Reveal };
    Some((real, act))
}

fn allowed_phone_file(real: &Path, roots: &[&Path]) -> bool {
    if !roots.iter().any(|root| root.parent().is_some() && real.starts_with(root)) {
        return false;
    }
    // `real` is resolved: on macOS `/etc` is a link to `/private/etc`
    if ["/etc", "/private/etc", "/proc", "/sys"].iter().any(|root| real.starts_with(root)) {
        return false;
    }
    if real.components().any(|c| matches!(c.as_os_str().to_string_lossy().to_ascii_lowercase().as_str(),
        ".ssh" | ".gnupg" | ".hermes" | ".omher" | ".claude" | ".codex" | ".gemini")) {
        return false;
    }
    for key in ["OMHER_HOME", "HERMES_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME"] {
        let Some(value) = std::env::var_os(key) else { continue };
        let dir = Path::new(&value);
        if dir.is_absolute() && (real.starts_with(dir) || dir.canonicalize().is_ok_and(|p| real.starts_with(p))) {
            return false;
        }
    }
    true
}

pub(crate) fn phone_path(
    sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>, home: Option<&Path>,
) -> Option<PathBuf> {
    let (root, current) = sessions.file_folders(id)?;
    let home = home.and_then(|p| p.canonicalize().ok());
    let relative = !Path::new(text).is_absolute() && !text.starts_with('~');
    let base = if relative {
        let actual = current.as_deref().or(root.as_deref())?;
        let reported = Path::new(cwd?);
        if !reported.is_absolute() || reported.canonicalize().ok()? != actual { return None; }
        Some(actual.to_str()?)
    } else {
        None
    };
    let real = resolve(text, base, home.as_deref(), cfg!(windows))?.canonicalize().ok()?;
    let roots: Vec<_> = [root.as_deref(), current.as_deref(), home.as_deref()].into_iter().flatten().collect();
    allowed_phone_file(&real, &roots).then_some(real)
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

fn decide_phone(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Option<(PathBuf, Act)> {
    let programs = sessions.front_programs(id)?;
    if reaches_elsewhere(&programs) {
        return None;
    }
    let home = crate::user_home().ok();
    let path = phone_path(sessions, id, text, cwd, home.as_deref())?;
    look(&path).filter(|(real, _)| *real == path)
}

/// Whether path `text` in terminal session `id` is a link now, and what a click on it would do.
pub fn probe(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Option<Act> {
    probe_for(sessions, id, text, cwd, crate::remote_web::is_headless())
}

pub fn probe_for(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>, phone: bool) -> Option<Act> {
    if phone {
        decide_phone(sessions, id, text, cwd).map(|(_, act)| act)
    } else {
        decide(sessions, id, text, cwd).map(|(_, act)| act)
    }
}

pub fn resolve_openable(sessions: &Sessions, id: u32, text: &str, cwd: Option<&str>) -> Option<PathBuf> {
    match decide_phone(sessions, id, text, cwd) {
        Some((real, Act::Open)) => Some(real),
        _ => None,
    }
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
        for bad in ["", "~", "~/", "~root/x", "//server/share/x", "\\\\server\\share\\x", "C:\\work\\a.txt", "/tmp/a\u{7}b", "/tmp/a\nb"] {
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
    fn only_an_allow_listed_extension_opens_and_everything_else_is_revealed() {
        // the allow-list: shown or edited, never run
        for name in ["notes.txt", "README.md", "a.markdown", "b.rst", "app.log", "data.json", "x.jsonl", "c.yaml", "c.yml", "Cargo.toml", "a.ini", "a.cfg", "a.conf", "t.csv", "t.tsv", "Cargo.lock", "a.diff", "a.patch", "main.rs", "main.go", "a.c", "a.h", "a.cc", "a.cpp", "a.hpp", "A.java", "a.kt", "a.swift", "a.mm", "a.cs", "a.ts", "a.tsx", "a.css", "a.scss", "a.sass", "a.less", "q.sql", "s.graphql", "s.proto", "C.vue", "C.svelte", "photo.PNG", "a.jpg", "a.jpeg", "a.gif", "a.webp", "a.bmp", "a.ico", "a.tif", "a.tiff", "a.heic", "a.avif", "report.pdf"] {
            assert!(opens(name, false, "", false) && opens(name, false, "", true), "{name}");
        }
        // what the reviews named: handlers that run code on open, on Windows, macOS or Linux
        let reviewed = ["m", "chm", "theme", "themepack", "deskthemepack", "pyzw", "wsb", "rbw", "ahk", "au3", "html", "htm", "xhtml", "svg", "mht", "webarchive", "js", "mjs", "cjs", "jsx", "py", "rb", "pl", "sh", "ps1", "bat", "cmd", "vbs", "wsf", "php", "lua", "tcl", "docx", "docm", "xlsx", "xlsm", "pptx", "pptm", "odt", "zip", "tar", "gz", "7z", "rar", "dmg", "iso", "img", "vhd", "vhdx"];
        // what the earlier deny-list held: still revealed
        let before = ["bash", "zsh", "fish", "csh", "tcsh", "ksh", "command", "tool", "pyw", "pyc", "pyo", "pyz", "awk", "com", "exe", "vbe", "jse", "wsh", "msc", "lnk", "url", "scr", "msi", "msp", "mst", "reg", "psm1", "psd1", "ps1xml", "psc1", "hta", "cpl", "pif", "application", "appref-ms", "gadget", "inf", "scf", "settingcontent-ms", "library-ms", "search-ms", "diagcab", "appx", "appxbundle", "msix", "msixbundle", "appinstaller", "jar", "jnlp", "app", "pkg", "mpkg", "terminal", "workflow", "action", "scpt", "scptd", "applescript", "webloc", "inetloc", "fileloc", "prefpane", "saver", "mobileconfig", "kext", "plugin", "osax", "service", "bundle", "xpc", "shortcut", "desktop", "appimage", "run", "bin", "deb", "rpm", "snap", "flatpakref", "flatpakrepo", "elf"];
        for ext in reviewed.iter().chain(&before) {
            assert!(!OPENS.contains(ext), "{ext} is on the allow-list");
            assert!(!opens(&format!("file.{ext}"), false, "", false) && !opens(&format!("file.{ext}"), false, "", true), "{ext}");
        }
        // no extension, a dotfile, an unknown extension, an execute bit, a name Windows trims to another extension
        for name in ["Makefile", "README", ".bashrc", "a.xyz", "a.", "evil.exe.", "evil.exe ", "a.txt.exe", "a.txt.lnk"] {
            assert!(!opens(name, false, "", false) && !opens(name, false, "", true), "{name}");
        }
        assert!(!opens("notes.txt", true, "", false), "an execute bit");
        // Windows drops trailing dots and spaces from a name; macOS and Linux do not, and type `notes.txt.` by content
        for name in ["notes.txt.", "notes.txt ", "notes.txt. ."] {
            assert!(opens(name, false, "", true), "Windows: {name:?} is a .txt");
            assert!(!opens(name, false, "", false), "elsewhere: {name:?} is no .txt");
        }
        // an allow-listed extension that PATHEXT names runs on that computer
        assert!(!opens("a.txt", false, ".COM;.EXE;.TXT", true));
        assert!(!opens("a.md", false, "md", true));
        assert!(opens("a.md", false, &format!("{PATHEXT_DEFAULT};"), true));
    }

    #[test]
    fn a_file_opens_only_where_nobody_else_can_swap_it() {
        let (me, my_gid, other_gid) = (501, 1001, 20);
        let dir = |uid: u32, gid: u32, mode: u32| Folder { uid, gid, mode };
        let t = |owner: u32, f: Folder, private: bool| trusted(owner, f, me, my_gid, || private);
        assert!(t(me, dir(me, my_gid, 0o40755), false));
        assert!(t(0, dir(0, 0, 0o40755), false), "root's file in root's folder");
        assert!(t(me, dir(0, 0, 0o40700), false));
        assert!(!t(502, dir(me, my_gid, 0o40755), true), "another user's file");
        assert!(!t(me, dir(502, my_gid, 0o40755), true), "another user's folder");
        // a group-writable folder: only this user's own primary group, with no other member (Ubuntu, Fedora: 0775)
        assert!(t(me, dir(me, my_gid, 0o40775), true), "this user's private group");
        assert!(!t(me, dir(me, my_gid, 0o40775), false), "this user's primary group, but others are in it");
        assert!(!t(me, dir(me, other_gid, 0o40775), true), "another group (macOS staff, a team's group)");
        // others may write: never, sticky or not, whatever the group
        assert!(!t(me, dir(0, 0, 0o41777), true), "a shared folder such as /tmp");
        assert!(!t(me, dir(me, my_gid, 0o40757), true), "a folder others may write");
        assert!(!t(me, dir(me, my_gid, 0o40777), true));
        // the group is asked about only when it matters
        assert!(trusted(me, dir(me, my_gid, 0o40755), me, my_gid, || panic!("not asked")));
        assert!(!trusted(me, dir(me, my_gid, 0o40757), me, my_gid, || panic!("not asked")));
    }

    #[test]
    fn a_group_is_this_users_own_only_when_named_after_them_and_listing_no_one_else() {
        let v = |n: &[&str]| n.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        // Ubuntu's and Fedora's group per user
        assert!(own_group("you", &v(&[]), "you"));
        assert!(own_group("you", &v(&["you"]), "you"));
        // a shared primary group lists none of the accounts whose primary group it is: its name tells it apart
        assert!(!own_group("users", &v(&[]), "you"), "openSUSE's users");
        assert!(!own_group("staff", &v(&[]), "you"), "a site's one group");
        assert!(!own_group("team", &v(&["you"]), "you"));
        // named after the user, but someone else is in it
        assert!(!own_group("you", &v(&["you", "alex"]), "you"));
        assert!(!own_group("you", &v(&["alex"]), "you"));
        assert!(!own_group("", &v(&[]), ""), "no name: no");
    }

    #[test]
    fn on_linux_only_a_desktop_environment_opens_by_name() {
        assert!(desktop_opener(true, Some("GNOME")));
        assert!(desktop_opener(true, Some("ubuntu:GNOME")));
        for none in [None, Some(""), Some("  ")] {
            assert!(!desktop_opener(true, none), "{none:?}");
        }
        // macOS and Windows type a file by its name whatever the variable says
        assert!(desktop_opener(false, None));
    }

    #[test]
    fn a_terminal_that_reaches_another_computer_has_no_file_links() {
        let v = |names: &[&str]| names.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        for name in ["fly", "flyctl", "heroku", "k9s", "virsh", "nc", "ncat", "netcat", "socat", "picocom", "minicom", "cu", "bwrap", "firejail", "unshare", "proot", "orb", "limactl", "lima", "multipass", "vagrant", "incus", "lxc", "machinectl", "systemd-nspawn", "toolbox", "distrobox"] {
            assert!(reaches_elsewhere(&[format!("/usr/local/bin/{name}")]), "{name}");
        }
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
        // this user's own folder, which nobody else may write (the temp root may be a shared /tmp)
        std::fs::set_permissions(&d, std::fs::Permissions::from_mode(0o700)).unwrap();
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
        // a Linux machine with no desktop session (CI) opens nothing: there the document is only revealed too
        let opened = if desktop_opener(cfg!(target_os = "linux"), std::env::var("XDG_CURRENT_DESKTOP").ok().as_deref()) { Act::Open } else { Act::Reveal };
        assert_eq!(look(&doc), Some((real(&doc), opened)));
        assert_eq!(look(&d.join("link.txt")), Some((real(&doc), opened)), "a link is followed");
        assert_eq!(look(&script), Some((real(&script), Act::Reveal)), "an execute bit");
        assert_eq!(look(&d.join("link-to-build.txt")), Some((real(&script), Act::Reveal)), "the target decides, not the link's name");
        assert_eq!(look(&sh), Some((real(&sh), Act::Reveal)), "a script by its extension");
        let plain = d.join("Makefile");
        std::fs::write(&plain, "all:\n").unwrap();
        assert_eq!(look(&plain), Some((real(&plain), Act::Reveal)), "no extension: typed by content, never opened");
        let page = d.join("index.html");
        std::fs::write(&page, "<script></script>").unwrap();
        assert_eq!(look(&page), Some((real(&page), Act::Reveal)), "the browser runs a page's script");
        // the same document in a folder others may write is only revealed
        std::fs::create_dir(d.join("shared")).unwrap();
        std::fs::set_permissions(d.join("shared"), std::fs::Permissions::from_mode(0o777)).unwrap();
        let swapped = d.join("shared").join("notes.txt");
        std::fs::write(&swapped, "x").unwrap();
        assert_eq!(look(&swapped), Some((real(&swapped), Act::Reveal)), "a folder others may write");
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
        // NFS, SMB, CIFS, SMB2, FUSE (sshfs), kAFS, Lustre and GFS2 among them
        for kind in [0x6969, 0x517B, 0xFF53_4D42, 0xFE53_4D42, 0x6573_5546, 0x6B41_4653, 0x0BD0_0BD0, 0x0116_1970] {
            assert!(NETWORK_FS.contains(&kind), "{kind:#x}");
        }
        // ext4, btrfs, xfs, tmpfs are local
        for kind in [0xEF53, 0x9123_683E, 0x5846_5342, 0x0102_1994] {
            assert!(!NETWORK_FS.contains(&kind), "{kind:#x}");
        }
    }
}
