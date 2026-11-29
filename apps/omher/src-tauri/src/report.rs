//! Report a problem (BOUNDARY rule 65): the operating system's name, its version and the CPU architecture, for the
//! new-issue text the page shows the person before anything opens (src/settings/report.ts). Read from the system
//! itself, with no program run and no file opened: macOS's `kern.osproductversion` (sysctl), Linux's kernel release
//! (`uname`), Windows' own version (`RtlGetVersion`). Only the numbers of the version leave here (`numbers`): a local
//! kernel name or a build tag after them can carry a name. The page checks them again and sends nothing itself.

use serde::Serialize;

#[derive(Debug, Serialize, PartialEq, Eq)]
pub struct System {
    /// `macOS`, `Windows` or `Linux`.
    pub os: &'static str,
    /// Numbers and dots only; none when the system did not say.
    pub version: Option<String>,
    /// Rust's name for the CPU architecture this build runs on (`aarch64`, `x86_64`).
    pub arch: &'static str,
}

/// The leading `1.2.3`-style numbers of a version (at most four parts), or none.
pub fn numbers(v: &str) -> Option<String> {
    let v = v.trim();
    let v = v.strip_prefix('v').unwrap_or(v);
    let mut parts: Vec<&str> = Vec::new();
    for part in v.split('.') {
        let digits: String = part.chars().take_while(|c| c.is_ascii_digit()).collect();
        if digits.is_empty() || digits.len() > 6 {
            break;
        }
        let whole = digits.len() == part.len();
        parts.push(&part[..digits.len()]);
        if !whole || parts.len() == 4 {
            break;
        }
    }
    (!parts.is_empty()).then(|| parts.join("."))
}

#[cfg(target_os = "macos")]
fn os_version() -> Option<String> {
    let name = c"kern.osproductversion";
    let mut buf = [0u8; 64];
    let mut len = buf.len();
    // SAFETY: sysctlbyname writes at most `len` bytes into `buf` and sets `len` to what it wrote
    let ok = unsafe { libc::sysctlbyname(name.as_ptr(), buf.as_mut_ptr().cast(), &mut len, std::ptr::null_mut(), 0) } == 0;
    if !ok {
        return None;
    }
    let text = std::str::from_utf8(&buf[..len.min(buf.len())]).ok()?.trim_end_matches('\0');
    numbers(text)
}

#[cfg(all(unix, not(target_os = "macos")))]
fn os_version() -> Option<String> {
    // SAFETY: uname fills the struct it is given
    let mut u: libc::utsname = unsafe { std::mem::zeroed() };
    if unsafe { libc::uname(&mut u) } != 0 {
        return None;
    }
    let release: Vec<u8> = u.release.iter().take_while(|&&c| c != 0).map(|&c| c as u8).collect();
    numbers(&String::from_utf8_lossy(&release))
}

#[cfg(windows)]
fn os_version() -> Option<String> {
    // RTL_OSVERSIONINFOW: GetVersionEx would answer what the manifest claims; RtlGetVersion answers the real version
    #[repr(C)]
    struct Info {
        size: u32,
        major: u32,
        minor: u32,
        build: u32,
        platform: u32,
        csd: [u16; 128],
    }
    #[link(name = "ntdll", kind = "raw-dylib")]
    extern "system" {
        fn RtlGetVersion(info: *mut Info) -> i32;
    }
    let mut info = Info { size: std::mem::size_of::<Info>() as u32, major: 0, minor: 0, build: 0, platform: 0, csd: [0; 128] };
    // SAFETY: the struct is the size it says, and RtlGetVersion only fills it
    if unsafe { RtlGetVersion(&mut info) } != 0 {
        return None;
    }
    numbers(&format!("{}.{}.{}", info.major, info.minor, info.build))
}

#[cfg(not(any(unix, windows)))]
fn os_version() -> Option<String> {
    None
}

pub fn this_system() -> System {
    let os = if cfg!(target_os = "macos") {
        "macOS"
    } else if cfg!(windows) {
        "Windows"
    } else {
        "Linux"
    };
    System { os, version: os_version(), arch: std::env::consts::ARCH }
}

/// The page's Report a problem dialog asks this once as it opens.
#[tauri::command]
pub fn report_system() -> System {
    this_system()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_version_keeps_its_numbers_only() {
        assert_eq!(numbers("15.6.1").as_deref(), Some("15.6.1"));
        assert_eq!(numbers("6.8.0-45-alice-laptop").as_deref(), Some("6.8.0"));
        assert_eq!(numbers("6.8.0+custom").as_deref(), Some("6.8.0"));
        assert_eq!(numbers("10.0.22631").as_deref(), Some("10.0.22631"));
        assert_eq!(numbers("1.2.3.4.5").as_deref(), Some("1.2.3.4"));
        assert_eq!(numbers("alice"), None);
        assert_eq!(numbers(""), None);
        assert_eq!(numbers("1234567"), None);
    }

    #[test]
    fn this_system_names_itself_and_reads_its_version() {
        let s = this_system();
        assert!(["macOS", "Windows", "Linux"].contains(&s.os));
        assert_eq!(s.arch, std::env::consts::ARCH);
        let v = s.version.expect("the system says its version");
        assert!(v.chars().all(|c| c.is_ascii_digit() || c == '.'), "{v}");
        // and nothing here runs a program or opens a file
        let me = include_str!("report.rs").replace("\r\n", "\n");
        let me = &me[..me.find("#[cfg(test)]").unwrap()];
        for banned in ["Command::new", "std::fs", "File::open", "env::var"] {
            assert!(!me.contains(banned), "{banned}");
        }
    }
}
