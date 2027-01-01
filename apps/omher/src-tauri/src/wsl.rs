//! Windows native omher <-> WSL2 backend integration (BOUNDARY rule 136).
//!
//! Lets the native Windows desktop app (WebView2) run `omher_bridge.py` directly inside a person-selected WSL2
//! distribution via fixed `%SystemRoot%\System32\wsl.exe` arguments (no `sshd` setup required), talking over WSL2's
//! loopback forwarding (`127.0.0.1:<port>`) with a per-launch random token handed on stdin.
//!
//! Opt-in state is one bounded file, `~/.omher/wsl.json` (`{"v":1,"distro":"Ubuntu"}`), written only by `wsl_use`
//! through a new temp file renamed into place and checked on every read (symlink, >4 KiB, invalid JSON, or invalid
//! distro name all read as local mode). Nothing runs on macOS or Linux.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Duration;

use serde::{Deserialize, Serialize};

/// The mode file is a few dozen bytes; anything larger is not one omher wrote.
pub const MAX_MODE_FILE: u64 = 4096;
/// Maximum bundled `omher_bridge.py` payload staged into `$HOME/.omher/wsl-bridge/omher_bridge.py`.
pub const MAX_BRIDGE_SCRIPT_BYTES: usize = 8 * 1024 * 1024;
/// Loopback reachability timeout when checking WSL2 -> Windows localhost forwarding.
const LOOPBACK_PROBE_TIMEOUT: Duration = Duration::from_millis(1500);
/// Bounded timeout for `wsl.exe` discovery, probe, and bridge staging helpers so a hung WSL VM never stalls startup.
const WSL_CMD_TIMEOUT: Duration = Duration::from_secs(15);

/// Fixed read-only POSIX probe executed inside a chosen WSL2 distro (`distro` is passed strictly as `-d <distro>`
/// argv, never interpolated into this script). Mirrors `bridge.rs::discover_python` precedence:
/// PM launcher (`exec <python>` or python shebang) -> venvs -> `command -v hermes`, never returning `/bin/sh` or `/usr/bin/env`.
const FIXED_PROBE_SCRIPT: &str = r#"
printf 'OMHER_WSL_HOME=%s\n' "$HOME"
is_py() {
  [ -n "${1:-}" ] && [ -x "$1" ] || return 1
  case "$(basename "$1")" in
    python|python[0-9]*) return 0 ;;
    *) return 1 ;;
  esac
}
from_launcher() {
  [ -r "${1:-}" ] || return 1
  first=$(head -n 1 "$1" 2>/dev/null || true)
  case "$first" in
    '#!'*)
      cand=$(printf '%s' "${first#\#!}" | awk '{print $1}')
      if is_py "$cand"; then printf '%s' "$cand"; return 0; fi
      ;;
  esac
  cand=$(awk '/^[[:space:]]*exec[[:space:]]+/ { gsub(/["'\'']/, "", $2); print $2; exit }' "$1" 2>/dev/null || true)
  if is_py "$cand"; then printf '%s' "$cand"; return 0; fi
  return 1
}
py=""
for h in "${HERMES_HOME:-}" "$HOME/.hermes"; do
  [ -n "$h" ] || continue
  cand=$(from_launcher "$h/hermes-agent/.hermes/bin/hermes" || true)
  if is_py "$cand"; then py="$cand"; break; fi
  for cand in "$h/hermes-agent/venv/bin/python" "$h/hermes-agent/.venv/bin/python" "$h/hermes-agent/venv/bin/python3" "$h/hermes-agent/.venv/bin/python3" "$h/venv/bin/python" "$h/.venv/bin/python"; do
    if is_py "$cand"; then py="$cand"; break 2; fi
  done
done
if [ -z "$py" ] && command -v hermes >/dev/null 2>&1; then
  launcher=$(command -v hermes)
  if command -v readlink >/dev/null 2>&1; then
    resolved=$(readlink -f "$launcher" 2>/dev/null || true)
    [ -n "$resolved" ] && launcher="$resolved"
  fi
  cand=$(from_launcher "$launcher" || true)
  if is_py "$cand"; then py="$cand"; fi
fi
printf 'OMHER_WSL_PYTHON=%s\n' "$py"
"#;

/// Fixed atomic owner-only bridge script staging inside the WSL2 distro (`omher_bridge.py` bytes arrive on stdin).
const FIXED_STAGE_SCRIPT: &str = r#"
set -eu
umask 077
d="$HOME/.omher/wsl-bridge"
mkdir -p "$d"
chmod 700 "$d"
tmp="$d/omher_bridge.py.tmp.$$"
trap 'rm -f "$tmp"' EXIT INT TERM
rm -f "$tmp"
cat > "$tmp"
chmod 600 "$tmp"
mv -f "$tmp" "$d/omher_bridge.py"
trap - EXIT INT TERM
printf 'OMHER_WSL_BRIDGE=%s\n' "$d/omher_bridge.py"
"#;

// ---------------------------------------------------------------------------------------------
// Pure data types & validation (unit tested on every OS)
// ---------------------------------------------------------------------------------------------

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WslMode {
    pub v: u32,
    pub distro: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct WslDistro {
    pub name: String,
    pub state: String,
    pub version: u8,
    pub default: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct WslProbe {
    pub distro: String,
    pub home: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub python: Option<String>,
    pub ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct WslStatus {
    pub mode: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub distro: Option<String>,
}

impl WslStatus {
    pub fn local() -> Self {
        Self { mode: "local", distro: None }
    }

    pub fn wsl(distro: String) -> Self {
        Self { mode: "wsl", distro: Some(distro) }
    }
}

/// Safe WSL distribution name: 1..=64 ASCII chars, starts with alphanumeric, allows `[A-Za-z0-9._-]`, never `..`.
pub fn valid_distro(name: &str) -> bool {
    let bytes = name.as_bytes();
    if bytes.is_empty() || bytes.len() > 64 {
        return false;
    }
    if !bytes[0].is_ascii_alphanumeric() {
        return false;
    }
    if name.contains("..") {
        return false;
    }
    bytes.iter().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
}

/// Strict absolute POSIX path returned by our probe/staging helper inside WSL2.
pub fn valid_posix_abs_path(path: &str) -> bool {
    if !path.starts_with('/') || path.len() > 1024 {
        return false;
    }
    if path.bytes().any(|b| b == 0 || b < 0x20 || b == 0x7f) {
        return false;
    }
    !path.split('/').any(|seg| seg == "..")
}

impl WslMode {
    pub fn new(distro: &str) -> Result<Self, String> {
        let trimmed = distro.trim();
        if !valid_distro(trimmed) {
            return Err("invalid WSL distribution name".into());
        }
        Ok(Self { v: 1, distro: trimmed.to_string() })
    }

    pub fn valid(&self) -> bool {
        self.v == 1 && valid_distro(&self.distro)
    }
}

/// Fixed `%SystemRoot%\System32\wsl.exe` location (same path rule 11 uses for WSL terminals).
pub fn wsl_exe<E: Fn(&str) -> Option<String>>(env: &E) -> PathBuf {
    let root = env("SystemRoot")
        .or_else(|| env("windir"))
        .filter(|v| !v.trim().is_empty())
        .unwrap_or_else(|| r"C:\Windows".to_string());
    let root = root.trim_end_matches('\\');
    PathBuf::from(format!(r"{root}\System32\wsl.exe"))
}

/// Decode `wsl.exe` stdout/stderr: handles UTF-16LE (with or without BOM, including localized CJK/Korean output
/// where only ASCII punctuation/newlines carry NUL bytes) as well as plain UTF-8 (stripping any leading UTF-8 BOM).
pub fn decode_wsl_output(bytes: &[u8]) -> String {
    if bytes.is_empty() {
        return String::new();
    }
    let has_utf16le_bom = bytes.len() >= 2 && bytes[0] == 0xFF && bytes[1] == 0xFE;
    let has_nul = bytes.contains(&0);
    let looks_utf16le = has_utf16le_bom || (bytes.len() >= 2 && bytes.len() % 2 == 0 && has_nul);
    if looks_utf16le {
        let slice = if has_utf16le_bom { &bytes[2..] } else { bytes };
        let units: Vec<u16> = slice
            .chunks_exact(2)
            .map(|c| u16::from_le_bytes([c[0], c[1]]))
            .collect();
        return String::from_utf16_lossy(&units).replace('\0', "").trim_start_matches('\u{feff}').to_string();
    }
    String::from_utf8_lossy(bytes).trim_start_matches('\u{feff}').to_string()
}

/// Split a row prefix (`"<name>   <state>"`) into `>= 2`-space-separated columns so multi-word localized states
/// (e.g. Korean `"실행 중"`, German `"Wird ausgeführt"`) stay intact while spaces inside an invalid distro name
/// are not split off into the state.
fn split_wide_columns(s: &str) -> Vec<&str> {
    let mut cols = Vec::new();
    let bytes = s.as_bytes();
    let mut i = 0;
    let mut start = 0;
    while i < bytes.len() {
        if bytes[i] == b' ' {
            let mut j = i;
            while j < bytes.len() && bytes[j] == b' ' {
                j += 1;
            }
            if j - i >= 2 {
                let part = s[start..i].trim();
                if !part.is_empty() {
                    cols.push(part);
                }
                start = j;
            }
            i = j;
        } else {
            i += 1;
        }
    }
    let tail = s[start..].trim();
    if !tail.is_empty() {
        cols.push(tail);
    }
    cols
}

/// Parse `wsl.exe --list --verbose` output into validated [`WslDistro`] rows.
/// Handles localized headers and multi-word localized states (Korean/German/French/etc.), `*` default marker,
/// extra whitespace, and skips invalid/empty rows.
pub fn parse_wsl_list(bytes: &[u8]) -> Vec<WslDistro> {
    let text = decode_wsl_output(bytes);
    let mut out = Vec::new();
    for raw_line in text.lines() {
        let line = raw_line.trim_end_matches('\r');
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let (default, rest) = match trimmed.strip_prefix('*') {
            Some(r) => (true, r.trim_start()),
            None => (false, trimmed),
        };
        let Some((before_ver, version_str)) = rest.rsplit_once(char::is_whitespace) else {
            continue;
        };
        let Ok(version) = version_str.trim().parse::<u8>() else {
            // Header row ("NAME STATE VERSION" or localized equivalent) has non-numeric last column
            continue;
        };
        let before_ver = before_ver.trim();
        let wide = split_wide_columns(before_ver);
        let (name, state) = if wide.len() >= 2 {
            (wide[0].to_string(), wide[1..].join(" "))
        } else {
            let mut ws = before_ver.split_whitespace();
            let Some(n) = ws.next() else { continue };
            let st: Vec<&str> = ws.collect();
            if st.is_empty() {
                continue;
            }
            (n.to_string(), st.join(" "))
        };
        if !valid_distro(&name) {
            continue;
        }
        if out.iter().any(|d: &WslDistro| d.name == name) {
            continue;
        }
        out.push(WslDistro { name, state, version, default });
    }
    // Put WSL2 distros first, default distro first within each version
    out.sort_by(|a, b| (b.version == 2).cmp(&(a.version == 2)).then(b.default.cmp(&a.default)).then(a.name.cmp(&b.name)));
    out
}

/// Parse markers printed by [`FIXED_PROBE_SCRIPT`].
pub fn parse_probe_output(distro: &str, text: &str) -> Result<WslProbe, String> {
    if !valid_distro(distro) {
        return Err("invalid WSL distribution name".into());
    }
    let mut home = String::new();
    let mut python: Option<String> = None;
    for raw in text.lines() {
        let line = raw.trim();
        if let Some(v) = line.strip_prefix("OMHER_WSL_HOME=") {
            let v = v.trim();
            if valid_posix_abs_path(v) {
                home = v.to_string();
            }
        } else if let Some(v) = line.strip_prefix("OMHER_WSL_PYTHON=") {
            let v = v.trim();
            if !v.is_empty() && valid_posix_abs_path(v) {
                python = Some(v.to_string());
            }
        }
    }
    if home.is_empty() {
        return Err(format!("could not read home directory in WSL2 ({distro})"));
    }
    let ok = python.is_some();
    Ok(WslProbe { distro: distro.to_string(), home, python, ok, error: None })
}

/// Parse `OMHER_WSL_BRIDGE=<abs_path>` printed by [`FIXED_STAGE_SCRIPT`].
pub fn parse_stage_output(text: &str) -> Result<String, String> {
    for raw in text.lines() {
        let line = raw.trim();
        if let Some(v) = line.strip_prefix("OMHER_WSL_BRIDGE=") {
            let v = v.trim();
            if valid_posix_abs_path(v) {
                return Ok(v.to_string());
            }
        }
    }
    Err("could not stage omher bridge inside WSL2".into())
}

/// Fixed argv passed to `%SystemRoot%\System32\wsl.exe` to run `omher_bridge.py` inside `distro`.
/// Token arrives strictly on stdin (`--token-stdin`), never argv or env; `--exit-on-stdin-eof` prevents orphans.
pub fn wsl_bridge_argv(distro: &str, python: &str, script: &str) -> Result<Vec<String>, String> {
    if !valid_distro(distro) {
        return Err("invalid WSL distribution name".into());
    }
    if !valid_posix_abs_path(python) {
        return Err("invalid WSL Python path".into());
    }
    if !valid_posix_abs_path(script) {
        return Err("invalid WSL bridge script path".into());
    }
    Ok(vec![
        "-d".into(),
        distro.to_string(),
        "--".into(),
        python.to_string(),
        script.to_string(),
        "--port".into(),
        "0".into(),
        "--app".into(),
        "--local-desktop".into(),
        "--token-stdin".into(),
        "--exit-on-stdin-eof".into(),
    ])
}

// ---------------------------------------------------------------------------------------------
// Persisted opt-in mode file (`~/.omher/wsl.json`)
// ---------------------------------------------------------------------------------------------

pub fn mode_path(home: &Path) -> PathBuf {
    home.join(".omher").join("wsl.json")
}

pub fn parse_mode(text: &str) -> Option<WslMode> {
    serde_json::from_str::<WslMode>(text).ok().filter(WslMode::valid)
}

/// Read `~/.omher/wsl.json` safely: symlink, >4 KiB, bad JSON, or invalid distro all read as `None` (local mode).
pub fn read_mode(home: &Path) -> Option<WslMode> {
    let path = mode_path(home);
    let meta = std::fs::symlink_metadata(&path).ok()?;
    if !meta.file_type().is_file() || meta.len() > MAX_MODE_FILE {
        return None;
    }
    let mut text = String::new();
    std::fs::File::open(&path).ok()?.take(MAX_MODE_FILE + 1).read_to_string(&mut text).ok()?;
    if text.len() as u64 > MAX_MODE_FILE {
        return None;
    }
    parse_mode(&text)
}

/// Write `~/.omher/wsl.json` atomically through a new temp file (never following symlinks, owner-only on Unix).
pub fn write_mode(home: &Path, mode: &WslMode) -> Result<(), String> {
    if !mode.valid() {
        return Err("invalid WSL distribution name".into());
    }
    let path = mode_path(home);
    let dir = path.parent().ok_or("no folder for wsl.json")?;
    std::fs::create_dir_all(dir).map_err(|e| format!("could not make {}: {e}", dir.display()))?;
    let body = serde_json::to_string_pretty(mode).map_err(|e| e.to_string())? + "\n";
    let tmp = dir.join("wsl.json.tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut open = std::fs::OpenOptions::new();
    open.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.mode(0o600);
    }
    let written = open.open(&tmp).and_then(|mut f| f.write_all(body.as_bytes()).and_then(|_| f.sync_all()));
    if let Err(e) = written {
        let _ = std::fs::remove_file(&tmp);
        return Err(format!("could not write {}: {e}", tmp.display()));
    }
    std::fs::rename(&tmp, &path).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        format!("could not write {}: {e}", path.display())
    })
}

/// Delete `~/.omher/wsl.json` (back to native Windows local mode). Missing file is fine.
pub fn clear_mode(home: &Path) -> Result<(), String> {
    let path = mode_path(home);
    match std::fs::remove_file(&path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("could not delete {}: {e}", path.display())),
    }
}

// ---------------------------------------------------------------------------------------------
// Windows WSL2 execution helpers (one Command::new choke point, no-op / refused off Windows)
// ---------------------------------------------------------------------------------------------

#[cfg(windows)]
fn no_console_window(cmd: &mut Command) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    cmd.creation_flags(CREATE_NO_WINDOW);
}

#[cfg(not(windows))]
fn no_console_window(_cmd: &mut Command) {}

/// The sole `Command::new` site in `wsl.rs`: enforces `session_end::may_start()`, fixed `wsl.exe` path,
/// `WSL_UTF8=1`, no console window on Windows, and `appimage::host_env`.
fn build_wsl_command(args: &[&str]) -> Result<Command, String> {
    crate::session_end::may_start()?;
    let exe = wsl_exe(&|k| std::env::var(k).ok());
    if !exe.is_file() {
        return Err("WSL is not installed on this computer".into());
    }
    let mut cmd = Command::new(exe);
    cmd.args(args)
        .env("WSL_UTF8", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    Ok(cmd)
}

/// Run a bounded `wsl.exe` child with optional stdin payload, draining stdout/stderr concurrently and killing+reaping
/// the child on timeout so a hung WSL VM never stalls app startup.
fn run_with_timeout(mut cmd: Command, stdin_bytes: Option<&[u8]>, timeout: Duration, label: &str) -> Result<std::process::Output, String> {
    if stdin_bytes.is_none() {
        cmd.stdin(Stdio::null());
    }
    let mut child = cmd.spawn().map_err(|e| format!("{label}: {e}"))?;
    let mut stdout = child.stdout.take();
    let mut stderr = child.stderr.take();
    let out_t = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut s) = stdout.take() {
            let _ = s.read_to_end(&mut buf);
        }
        buf
    });
    let err_t = std::thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut s) = stderr.take() {
            let _ = s.read_to_end(&mut buf);
        }
        buf
    });
    let mut write_err: Option<std::io::Error> = None;
    if let (Some(bytes), Some(mut stdin)) = (stdin_bytes, child.stdin.take()) {
        if let Err(e) = stdin.write_all(bytes) {
            write_err = Some(e);
        }
        // Drop stdin so the child sees EOF and exits cleanly.
    }
    let deadline = std::time::Instant::now() + timeout;
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if std::time::Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    let _ = out_t.join();
                    let _ = err_t.join();
                    return Err(format!("{label} timed out after {} s", timeout.as_secs()));
                }
                std::thread::sleep(Duration::from_millis(25));
            }
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = out_t.join();
                let _ = err_t.join();
                return Err(format!("{label}: {e}"));
            }
        }
    };
    let stdout = out_t.join().unwrap_or_default();
    let stderr = err_t.join().unwrap_or_default();
    if let Some(e) = write_err {
        if status.success() {
            return Err(format!("{label}: could not write stdin: {e}"));
        }
    }
    Ok(std::process::Output { status, stdout, stderr })
}

/// List installed WSL distributions on Windows. Always returns an empty list on macOS/Linux without spawning anything.
pub fn list_distros() -> Result<Vec<WslDistro>, String> {
    if !cfg!(windows) {
        return Ok(Vec::new());
    }
    let exe = wsl_exe(&|k| std::env::var(k).ok());
    if !exe.is_file() {
        return Ok(Vec::new());
    }
    let cmd = build_wsl_command(&["--list", "--verbose"])?;
    let output = run_with_timeout(cmd, None, WSL_CMD_TIMEOUT, "could not list WSL distributions")?;
    if !output.status.success() {
        let err = decode_wsl_output(&output.stderr);
        let msg = err.lines().find(|l| !l.trim().is_empty()).unwrap_or("wsl --list failed");
        return Err(msg.trim().to_string());
    }
    Ok(parse_wsl_list(&output.stdout))
}

/// Read-only probe of `$HOME` and Hermes Python inside `distro`.
pub fn probe_distro(distro: &str) -> Result<WslProbe, String> {
    if !valid_distro(distro) {
        return Err("invalid WSL distribution name".into());
    }
    if !cfg!(windows) {
        return Err("WSL2 backend is only available on Windows".into());
    }
    let cmd = build_wsl_command(&["-d", distro, "--", "sh", "-lc", FIXED_PROBE_SCRIPT])?;
    let output = run_with_timeout(cmd, None, WSL_CMD_TIMEOUT, &format!("could not inspect WSL2 ({distro})"))?;
    if !output.status.success() {
        let err = decode_wsl_output(&output.stderr);
        let msg = err.lines().find(|l| !l.trim().is_empty()).unwrap_or("WSL2 distro could not be started");
        return Err(format!("WSL2 ({distro}): {}", msg.trim()));
    }
    let text = decode_wsl_output(&output.stdout);
    parse_probe_output(distro, &text)
}

/// Stage the bundled `omher_bridge.py` bytes owner-only into `$HOME/.omher/wsl-bridge/omher_bridge.py` inside `distro`.
pub fn stage_bridge_script(distro: &str, script_bytes: &[u8]) -> Result<String, String> {
    if !valid_distro(distro) {
        return Err("invalid WSL distribution name".into());
    }
    if !cfg!(windows) {
        return Err("WSL2 backend is only available on Windows".into());
    }
    if script_bytes.is_empty() || script_bytes.len() > MAX_BRIDGE_SCRIPT_BYTES {
        return Err("bundled omher bridge script has an unexpected size".into());
    }
    let cmd = build_wsl_command(&["-d", distro, "--", "sh", "-c", FIXED_STAGE_SCRIPT])?;
    let output = run_with_timeout(
        cmd,
        Some(script_bytes),
        WSL_CMD_TIMEOUT,
        &format!("could not stage bridge in WSL2 ({distro})"),
    )?;
    if !output.status.success() {
        let err = decode_wsl_output(&output.stderr);
        let msg = err.lines().find(|l| !l.trim().is_empty()).unwrap_or("staging exited with an error");
        return Err(format!("WSL2 ({distro}): {}", msg.trim()));
    }
    parse_stage_output(&decode_wsl_output(&output.stdout))
}

/// Verify that Windows loopback (`127.0.0.1:<port>`) reaches the bridge inside WSL2.
/// Catches `.wslconfig` `localhostForwarding=false` cleanly with an actionable error instead of an endless reconnect loop.
pub fn check_loopback_reachable(port: u16, distro: &str) -> Result<(), String> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, LOOPBACK_PROBE_TIMEOUT).map(|_| ()).map_err(|_| {
        format!(
            "WSL2 ({distro}) started the bridge on 127.0.0.1:{port}, but Windows could not reach it over localhost. Check that localhostForwarding=true is enabled in %USERPROFILE%\\.wslconfig."
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp_home(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("omher-wsl-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn validates_distro_names_and_posix_paths() {
        for ok in ["Ubuntu", "Ubuntu-24.04", "Debian", "Arch_Linux", "openSUSE-Tumbleweed"] {
            assert!(valid_distro(ok), "{ok}");
        }
        for bad in ["", "-d", "Ubuntu 24", "Ubuntu;rm", "a/b", "a\\b", "..", "a..b", "a\nb", "a\0b"] {
            assert!(!valid_distro(bad), "{bad:?}");
        }
        assert!(valid_posix_abs_path("/home/demo/.hermes/hermes-agent/.venv/bin/python"));
        assert!(!valid_posix_abs_path("relative/python"));
        assert!(!valid_posix_abs_path("/home/demo/../etc/passwd"));
        assert!(!valid_posix_abs_path("/home/demo\n/bin/sh"));
    }

    #[test]
    fn decodes_utf16le_bom_and_nul_interleaved_wsl_list_output() {
        let sample = "  NAME                   STATE           VERSION\r\n* Ubuntu-24.04           Running         2\r\n  docker-desktop         Stopped         2\r\n  Ubuntu-Legacy          Stopped         1\r\n  bad distro name        Stopped         2\r\n";
        // Encode as UTF-16LE with BOM (exact Windows wsl.exe default!)
        let mut utf16 = vec![0xFFu8, 0xFEu8];
        for u in sample.encode_utf16() {
            utf16.extend_from_slice(&u.to_le_bytes());
        }
        let parsed = parse_wsl_list(&utf16);
        assert_eq!(
            parsed,
            vec![
                WslDistro { name: "Ubuntu-24.04".into(), state: "Running".into(), version: 2, default: true },
                WslDistro { name: "docker-desktop".into(), state: "Stopped".into(), version: 2, default: false },
                WslDistro { name: "Ubuntu-Legacy".into(), state: "Stopped".into(), version: 1, default: false },
            ]
        );
        // UTF-8 input parses identically
        assert_eq!(parse_wsl_list(sample.as_bytes()), parsed);

        // Localized multi-word Windows states (Korean + German) + BOM-less UTF-16LE
        let localized = "  NAME                   STATE           VERSION\r\n* Ubuntu-24.04           실행 중         2\r\n  Debian                 Wird ausgeführt 2\r\n";
        let mut bomless = Vec::new();
        for u in localized.encode_utf16() {
            bomless.extend_from_slice(&u.to_le_bytes());
        }
        assert_eq!(
            parse_wsl_list(&bomless),
            vec![
                WslDistro { name: "Ubuntu-24.04".into(), state: "실행 중".into(), version: 2, default: true },
                WslDistro { name: "Debian".into(), state: "Wird ausgeführt".into(), version: 2, default: false },
            ]
        );
    }

    #[test]
    fn parses_probe_and_stage_markers_and_builds_fixed_argv() {
        let probe = parse_probe_output(
            "Ubuntu",
            "OMHER_WSL_HOME=/home/demo\nOMHER_WSL_PYTHON=/home/demo/.hermes/hermes-agent/.venv/bin/python\n",
        )
        .unwrap();
        assert!(probe.ok);
        assert_eq!(probe.home, "/home/demo");
        assert_eq!(probe.python.as_deref(), Some("/home/demo/.hermes/hermes-agent/.venv/bin/python"));

        let missing = parse_probe_output("Ubuntu", "OMHER_WSL_HOME=/home/demo\nOMHER_WSL_PYTHON=\n").unwrap();
        assert!(!missing.ok);
        assert_eq!(missing.python, None);

        let staged = parse_stage_output("OMHER_WSL_BRIDGE=/home/demo/.omher/wsl-bridge/omher_bridge.py\n").unwrap();
        assert_eq!(staged, "/home/demo/.omher/wsl-bridge/omher_bridge.py");

        let argv = wsl_bridge_argv("Ubuntu", probe.python.as_deref().unwrap(), &staged).unwrap();
        assert_eq!(
            argv,
            vec![
                "-d",
                "Ubuntu",
                "--",
                "/home/demo/.hermes/hermes-agent/.venv/bin/python",
                "/home/demo/.omher/wsl-bridge/omher_bridge.py",
                "--port",
                "0",
                "--app",
                "--local-desktop",
                "--token-stdin",
                "--exit-on-stdin-eof",
            ]
        );
        assert!(wsl_bridge_argv("bad name", "/usr/bin/python3", &staged).is_err());
        assert!(wsl_bridge_argv("Ubuntu", "python3", &staged).is_err());
    }

    #[test]
    fn mode_file_round_trips_and_rejects_symlinks_or_oversized_files() {
        let home = tmp_home("rt");
        assert_eq!(read_mode(&home), None);
        let m = WslMode::new("Ubuntu-24.04").unwrap();
        write_mode(&home, &m).unwrap();
        assert_eq!(read_mode(&home), Some(m.clone()));
        assert!(!home.join(".omher/wsl.json.tmp").exists());

        // Oversized file reads as local mode
        std::fs::write(mode_path(&home), " ".repeat((MAX_MODE_FILE + 10) as usize)).unwrap();
        assert_eq!(read_mode(&home), None);

        // Symlink reads as local mode
        #[cfg(unix)]
        {
            let target = home.join("other.json");
            std::fs::write(&target, r#"{"v":1,"distro":"Ubuntu"}"#).unwrap();
            let _ = std::fs::remove_file(mode_path(&home));
            std::os::unix::fs::symlink(&target, mode_path(&home)).unwrap();
            assert_eq!(read_mode(&home), None);
        }

        clear_mode(&home).unwrap();
        assert_eq!(read_mode(&home), None);
        let _ = std::fs::remove_dir_all(&home);
    }
}
