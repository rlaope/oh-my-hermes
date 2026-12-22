//! Local execution authority for Hermes v1.0.0's reverse `user_device` bridge (OMHER-BOUNDARY rule 92).
//!
//! When a remote or Hermes Cloud agent is allowed to act on this computer, the Rust shell — never
//! the webview and never the remote gateway — is the sole authority:
//!
//! - Default mode is ALWAYS `off` (`~/.omher/user-device.json`, 0600, symlink-refused with O_NOFOLLOW).
//! - When `off`, `declaration()` returns `UserDeviceOff` (`{ device_id, mode: "off" }`) with zero
//!   machine facts (no hostname, username, home, OS, or shell) so remote backends learn nothing.
//! - Every `device.exec` requires: `session_end::may_start()`, `device_id` match (else 4404),
//!   mode != `off` (else 4403), and a valid unexpired cryptographic grant minted by this process
//!   (else 4403). `session` grants ALWAYS require a non-empty `session_key` and match it on every
//!   exec; `once` grants are consumed atomically under lock BEFORE spawning (no replay) and also
//!   enforce `session_key` when bound.
//! - Child processes run with a strict safe-env allowlist (filtered through `appimage::host_env_edits`
//!   so Linux AppImages never leak `$APPDIR` or re-inject non-allowlisted parent env vars), inside
//!   their own process group (`setsid` on Unix) or Win32 Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`
//!   on Windows) so `cancel`, `revoke_all`, `timeout_s`, shell exit (lingering background descendants),
//!   and app quit terminate the entire tree immediately.
//! - Changing mode drops all grants immediately; switching to `off` or calling `revoke_all` (also
//!   run at app quit) kills all running child process trees immediately even if disk persistence fails.

use std::collections::{HashMap, VecDeque};
use std::ffi::OsString;
use std::fs;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use regex::Regex;
use serde::{Deserialize, Serialize};

const OMHER_DIR: &str = ".omher";
const DEVICE_ID_FILE: &str = "device-id";
const CONFIG_FILE: &str = "user-device.json";

const ONCE_TTL_SECS: u64 = 300;
const SESSION_TTL_SECS: u64 = 3600;
const DEFAULT_TIMEOUT_SECS: u64 = 180;
const MAX_TIMEOUT_SECS: u64 = 600;
const MAX_COMMAND_BYTES: usize = 256 * 1024;
const MAX_STDIN_BYTES: usize = 1024 * 1024;
const MAX_OUTPUT_BYTES: usize = 128 * 1024;
const MAX_AUDIT_ENTRIES: usize = 50;
const MAX_SUMMARY_LEN: usize = 240;

pub const ERR_REFUSED: i32 = 4403;
pub const ERR_WRONG_DEVICE: i32 = 4404;
pub const ERR_EXEC_FAILED: i32 = 4500;

/// Strict allowlist of safe environment variables passed to `device.exec` children.
/// Every secret/credential variable (`*_API_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`,
/// `*_CREDENTIAL*`, `AWS_*`, `GITHUB_*`, `GH_*`, `ANTHROPIC_*`, `OPENAI_*`, `NOUS_*`,
/// `HERMES_*`, `OMHER_*`, `SLACK_*`, `DISCORD_*`, `TELEGRAM_*`, `DATABASE_URL`, `REDIS_URL`,
/// `*PRIVATE_KEY*`) is excluded by construction.
const SAFE_ENV_KEYS: &[&str] = &[
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TERM",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "SYSTEMROOT",
    "COMSPEC",
    "WINDIR",
    "PATHEXT",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMFILES",
    "PROGRAMFILES(X86)",
    "MSYSTEM",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "XDG_RUNTIME_DIR",
];

// ── Windows Win32 Job Object FFI (zero external crates) ──────────────────────────────────────

#[cfg(windows)]
mod win_job {
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;

    type Handle = *mut c_void;

    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: u32 = 9;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    #[repr(C)]
    #[derive(Default)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Default)]
    struct BasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ExtendedLimitInformation {
        basic_limit_information: BasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(lp_job_attributes: *mut c_void, lp_name: *const u16) -> Handle;
        fn SetInformationJobObject(
            h_job: Handle,
            job_object_information_class: u32,
            lp_job_object_information: *const c_void,
            cb_job_object_information_length: u32,
        ) -> i32;
        fn AssignProcessToJobObject(h_job: Handle, h_process: Handle) -> i32;
        fn TerminateJobObject(h_job: Handle, u_exit_code: u32) -> i32;
        fn CloseHandle(h_object: Handle) -> i32;
    }

    pub struct WinJob {
        handle: Handle,
    }

    // Win32 job object handles are safe to share across threads for TerminateJobObject / CloseHandle.
    unsafe impl Send for WinJob {}
    unsafe impl Sync for WinJob {}

    impl WinJob {
        pub fn attach(child: &Child) -> Option<Self> {
            unsafe {
                let handle = CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
                if handle.is_null() {
                    return None;
                }
                let mut info = ExtendedLimitInformation::default();
                info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok_set = SetInformationJobObject(
                    handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    (&info as *const ExtendedLimitInformation).cast::<c_void>(),
                    std::mem::size_of::<ExtendedLimitInformation>() as u32,
                );
                if ok_set == 0 {
                    let _ = CloseHandle(handle);
                    return None;
                }
                let proc_handle = child.as_raw_handle();
                if AssignProcessToJobObject(handle, proc_handle) == 0 {
                    let _ = CloseHandle(handle);
                    return None;
                }
                Some(Self { handle })
            }
        }

        pub fn terminate(&self) {
            unsafe {
                let _ = TerminateJobObject(self.handle, 1);
            }
        }
    }

    impl Drop for WinJob {
        fn drop(&mut self) {
            unsafe {
                let _ = CloseHandle(self.handle);
            }
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum DeviceMode {
    Off,
    Ask,
    Always,
}

impl Default for DeviceMode {
    fn default() -> Self {
        Self::Off
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum GrantScope {
    Once,
    Session,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct DeviceRpcError {
    pub code: i32,
    pub message: String,
}

impl DeviceRpcError {
    fn new(code: i32, message: impl Into<String>) -> Self {
        Self { code, message: message.into() }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeviceActiveDescriptor {
    pub device_id: String,
    pub mode: DeviceMode,
    pub os: String,
    pub os_version: String,
    pub arch: String,
    pub hostname: String,
    pub username: String,
    pub home: String,
    pub shell: String,
    pub shell_available: bool,
    pub cwd: String,
    pub temp_dir: String,
    pub computer_use: bool,
    pub app_version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeviceOffDescriptor {
    pub device_id: String,
    pub mode: DeviceMode,
}

/// Wire payload for `client.capabilities { device: ... }`.
/// When `Off`, carries only `device_id` and `mode: "off"` — never machine facts.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(untagged)]
pub enum DeviceDeclaration {
    Off(DeviceOffDescriptor),
    Active(DeviceActiveDescriptor),
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GrantInfo {
    pub id_prefix: String,
    pub scope: GrantScope,
    pub session_key: Option<String>,
    pub tool: String,
    pub summary: String,
    pub expires_in_s: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AuditEntry {
    pub at_ms: u64,
    pub exec_id: String,
    pub tool: String,
    pub summary: String,
    pub exit_code: Option<i32>,
    pub outcome: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DeviceStateSnapshot {
    pub device_id: String,
    pub mode: DeviceMode,
    pub shell_available: bool,
    pub shell: String,
    pub declaration: DeviceDeclaration,
    pub grants: Vec<GrantInfo>,
    pub running_count: usize,
    pub audit: Vec<AuditEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MintGrantResult {
    pub ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub grant: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub scope: Option<GrantScope>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub expires_in_s: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<DeviceRpcError>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExecParams {
    pub device_id: String,
    pub exec_id: String,
    pub grant: String,
    pub command: String,
    #[serde(default)]
    pub login: bool,
    #[serde(default)]
    pub timeout_s: Option<u64>,
    #[serde(default)]
    pub stdin: Option<String>,
    #[serde(default)]
    pub cwd: Option<String>,
    #[serde(default)]
    pub session_key: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExecResult {
    pub ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub output: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub truncated: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<DeviceRpcError>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CancelResult {
    pub ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cancelled: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<DeviceRpcError>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReleaseResult {
    pub ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub released: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub error: Option<DeviceRpcError>,
}

#[derive(Debug, Serialize, Deserialize)]
struct PersistedConfig {
    mode: DeviceMode,
}

#[derive(Debug, Clone)]
struct GrantRecord {
    scope: GrantScope,
    session_key: Option<String>,
    tool: String,
    summary: String,
    expires_at: Instant,
}

#[derive(Clone)]
struct RunningHandle {
    cancel_flag: Arc<AtomicBool>,
    #[cfg(unix)]
    pid: u32,
    #[cfg(windows)]
    job: Option<Arc<win_job::WinJob>>,
}

impl RunningHandle {
    fn kill_tree(&self) {
        self.cancel_flag.store(true, Ordering::SeqCst);
        #[cfg(unix)]
        {
            if self.pid > 0 {
                // Child runs in its own session/process group (setsid); negative pid kills the whole tree.
                unsafe {
                    let _ = libc::kill(-(self.pid as libc::pid_t), libc::SIGKILL);
                }
            }
        }
        #[cfg(windows)]
        {
            if let Some(ref job) = self.job {
                job.terminate();
            }
        }
    }
}

#[derive(Clone)]
enum RunningSlot {
    /// Reserved atomically before `spawn` so concurrent duplicate `exec_id` calls cannot race.
    Pending(Arc<AtomicBool>),
    Active(RunningHandle),
}

impl RunningSlot {
    fn kill_tree(&self) {
        match self {
            RunningSlot::Pending(flag) => flag.store(true, Ordering::SeqCst),
            RunningSlot::Active(handle) => handle.kill_tree(),
        }
    }
}

/// RAII guard that removes `exec_id` from `inner.running` on any exit path.
struct RunningGuard<'a> {
    inner: &'a Mutex<Inner>,
    exec_id: String,
}

impl Drop for RunningGuard<'_> {
    fn drop(&mut self) {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        guard.running.remove(&self.exec_id);
    }
}

struct Inner {
    mode: DeviceMode,
    device_id: String,
    grants: HashMap<String, GrantRecord>,
    running: HashMap<String, RunningSlot>,
    audit: VecDeque<AuditEntry>,
}

pub struct UserDevice {
    home: PathBuf,
    app_version: String,
    /// Serializes config persistence + mode transitions (always acquired BEFORE `inner`).
    config_lock: Mutex<()>,
    inner: Mutex<Inner>,
}

struct TailBuffer {
    bytes: VecDeque<u8>,
    cap: usize,
    truncated: bool,
}

impl TailBuffer {
    fn new(cap: usize) -> Self {
        Self { bytes: VecDeque::with_capacity(cap.min(16 * 1024)), cap, truncated: false }
    }

    fn push(&mut self, chunk: &[u8]) {
        if chunk.is_empty() {
            return;
        }
        if chunk.len() >= self.cap {
            self.bytes.clear();
            self.bytes.extend(&chunk[chunk.len() - self.cap..]);
            self.truncated = true;
            return;
        }
        let overflow = (self.bytes.len() + chunk.len()).saturating_sub(self.cap);
        if overflow > 0 {
            self.bytes.drain(..overflow);
            self.truncated = true;
        }
        self.bytes.extend(chunk);
    }

    fn into_string(self) -> (String, bool) {
        let raw: Vec<u8> = self.bytes.into_iter().collect();
        (String::from_utf8_lossy(&raw).into_owned(), self.truncated)
    }
}

impl UserDevice {
    pub fn new(home: PathBuf, app_version: impl Into<String>) -> Self {
        let device_id = load_or_create_device_id(&home).unwrap_or_else(|_| fallback_ephemeral_device_id());
        let mode = load_mode(&home).unwrap_or(DeviceMode::Off);
        Self {
            home,
            app_version: app_version.into(),
            config_lock: Mutex::new(()),
            inner: Mutex::new(Inner {
                mode,
                device_id,
                grants: HashMap::new(),
                running: HashMap::new(),
                audit: VecDeque::new(),
            }),
        }
    }

    pub fn state(&self) -> DeviceStateSnapshot {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        purge_expired(&mut guard.grants, Instant::now());
        self.snapshot_locked(&guard)
    }

    pub fn set_mode(&self, mode: DeviceMode) -> Result<DeviceStateSnapshot, String> {
        let _cfg = self.config_lock.lock().unwrap_or_else(|e| e.into_inner());
        let save_res = save_mode(&self.home, mode);
        // Fail-closed: if turning Off, ALWAYS disable in-memory, clear grants, and kill running
        // children even if disk persistence returned an error.
        if mode != DeviceMode::Off {
            save_res?;
            let snap = {
                let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
                guard.mode = mode;
                guard.grants.clear();
                self.snapshot_locked(&guard)
            };
            return Ok(snap);
        }
        let to_kill: Vec<RunningSlot>;
        let snap = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            guard.mode = DeviceMode::Off;
            guard.grants.clear();
            to_kill = guard.running.values().cloned().collect();
            self.snapshot_locked(&guard)
        };
        for slot in to_kill {
            slot.kill_tree();
        }
        save_res?;
        Ok(snap)
    }

    /// Kill-switch: switch to `off`, persist, drop all grants, and immediately terminate every
    /// running child process tree.
    pub fn revoke_all(&self) -> Result<DeviceStateSnapshot, String> {
        self.set_mode(DeviceMode::Off)
    }

    /// Silent best-effort cleanup for `quit_cleanup` (never panics or blocks exit).
    pub fn quit(&self) {
        let to_kill: Vec<RunningSlot> = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            guard.grants.clear();
            guard.running.values().cloned().collect()
        };
        for slot in to_kill {
            slot.kill_tree();
        }
    }

    pub fn mint_grant(
        &self,
        device_id: &str,
        scope: GrantScope,
        session_key: Option<String>,
        tool: &str,
        summary: &str,
    ) -> MintGrantResult {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let now = Instant::now();
        purge_expired(&mut guard.grants, now);

        if device_id != guard.device_id {
            return MintGrantResult {
                ok: false,
                grant: None,
                scope: None,
                expires_in_s: None,
                error: Some(DeviceRpcError::new(ERR_WRONG_DEVICE, "request is for another device")),
            };
        }
        if guard.mode == DeviceMode::Off {
            return MintGrantResult {
                ok: false,
                grant: None,
                scope: None,
                expires_in_s: None,
                error: Some(DeviceRpcError::new(ERR_REFUSED, "execution on this computer is off")),
            };
        }
        let clean_session = session_key.and_then(|s| {
            let t = s.trim().to_string();
            if t.is_empty() { None } else { Some(t) }
        });
        // Session grants MUST be bound to a concrete chat session_key (never a global wildcard).
        if scope == GrantScope::Session && clean_session.is_none() {
            return MintGrantResult {
                ok: false,
                grant: None,
                scope: None,
                expires_in_s: None,
                error: Some(DeviceRpcError::new(ERR_REFUSED, "session grant requires a chat session key")),
            };
        }
        let ttl = match scope {
            GrantScope::Once => ONCE_TTL_SECS,
            GrantScope::Session => SESSION_TTL_SECS,
        };
        let token = match random_hex(24) {
            Ok(t) => t,
            Err(e) => {
                return MintGrantResult {
                    ok: false,
                    grant: None,
                    scope: None,
                    expires_in_s: None,
                    error: Some(DeviceRpcError::new(ERR_EXEC_FAILED, format!("could not generate grant: {e}"))),
                };
            }
        };
        guard.grants.insert(
            token.clone(),
            GrantRecord {
                scope,
                session_key: clean_session,
                tool: truncate_chars(tool.trim(), 64),
                summary: truncate_chars(&mask_secrets(summary.trim()), MAX_SUMMARY_LEN),
                expires_at: now + Duration::from_secs(ttl),
            },
        );
        MintGrantResult {
            ok: true,
            grant: Some(token),
            scope: Some(scope),
            expires_in_s: Some(ttl),
            error: None,
        }
    }

    pub fn release_grant(&self, device_id: &str, grant: &str) -> ReleaseResult {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if device_id != guard.device_id {
            return ReleaseResult {
                ok: false,
                released: None,
                error: Some(DeviceRpcError::new(ERR_WRONG_DEVICE, "request is for another device")),
            };
        }
        guard.grants.remove(grant);
        ReleaseResult { ok: true, released: Some(true), error: None }
    }

    pub fn cancel_exec(&self, device_id: &str, exec_id: &str) -> CancelResult {
        let slot = {
            let guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            if device_id != guard.device_id {
                return CancelResult {
                    ok: false,
                    cancelled: None,
                    error: Some(DeviceRpcError::new(ERR_WRONG_DEVICE, "request is for another device")),
                };
            }
            // `run_exec` keeps it under the trimmed id
            guard.running.get(exec_id.trim()).cloned()
        };
        if let Some(s) = slot {
            s.kill_tree();
            CancelResult { ok: true, cancelled: Some(true), error: None }
        } else {
            CancelResult { ok: true, cancelled: Some(false), error: None }
        }
    }

    /// Execute one shell command under a validated grant.
    /// This is the ONLY production process-spawn site in `user_device.rs`.
    pub fn run_exec(&self, params: ExecParams) -> ExecResult {
        if let Err(e) = crate::session_end::may_start() {
            return exec_err(ERR_REFUSED, e);
        }
        let exec_id = params.exec_id.trim().to_string();
        if exec_id.is_empty() || exec_id.len() > 64 {
            return exec_err(ERR_EXEC_FAILED, "invalid exec_id");
        }
        if params.command.len() > MAX_COMMAND_BYTES {
            return exec_err(ERR_EXEC_FAILED, "command exceeds size limit");
        }
        if let Some(ref s) = params.stdin {
            if s.len() > MAX_STDIN_BYTES {
                return exec_err(ERR_EXEC_FAILED, "stdin exceeds size limit");
            }
        }
        let Some(shell_path) = detect_shell_path() else {
            return exec_err(ERR_REFUSED, "no POSIX shell available on this computer");
        };

        let cancel_flag = Arc::new(AtomicBool::new(false));

        // Atomically verify mode, device_id, session_key, grant, and reserve exec_id — consuming
        // `once` grants BEFORE spawning so neither replay nor duplicate exec_id can race.
        let (tool, fallback_summary) = {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            let now = Instant::now();
            purge_expired(&mut guard.grants, now);

            if params.device_id != guard.device_id {
                return exec_err(ERR_WRONG_DEVICE, "request is for another device");
            }
            if guard.mode == DeviceMode::Off {
                return exec_err(ERR_REFUSED, "execution on this computer is off");
            }
            if guard.running.contains_key(&exec_id) {
                return exec_err(ERR_EXEC_FAILED, "exec_id is already running");
            }
            let Some(rec) = guard.grants.get(&params.grant).cloned() else {
                return exec_err(ERR_REFUSED, "missing or expired execution grant");
            };
            if rec.expires_at <= now {
                guard.grants.remove(&params.grant);
                return exec_err(ERR_REFUSED, "execution grant expired");
            }
            let supplied_session = params.session_key.as_deref().map(str::trim).unwrap_or("");
            match rec.scope {
                GrantScope::Session => {
                    let Some(ref bound) = rec.session_key else {
                        return exec_err(ERR_REFUSED, "session grant is missing session binding");
                    };
                    if supplied_session != bound {
                        return exec_err(ERR_REFUSED, "grant is scoped to a different chat session");
                    }
                }
                GrantScope::Once => {
                    if let Some(ref bound) = rec.session_key {
                        if supplied_session != bound {
                            return exec_err(ERR_REFUSED, "grant is scoped to a different chat session");
                        }
                    }
                }
            }
            if rec.scope == GrantScope::Once {
                // Consume atomically before spawn so a replay cannot race.
                guard.grants.remove(&params.grant);
            }
            guard.running.insert(exec_id.clone(), RunningSlot::Pending(Arc::clone(&cancel_flag)));
            (rec.tool, rec.summary)
        };

        // Ensures exec_id is ALWAYS removed from `guard.running` on every exit path.
        let _slot_guard = RunningGuard { inner: &self.inner, exec_id: exec_id.clone() };

        // Log the ACTUAL executed command (masked), not a stale initial grant summary.
        let audit_summary = if params.command.trim().is_empty() {
            fallback_summary
        } else {
            params.command.trim().to_string()
        };

        let cwd_path = match resolve_cwd(&self.home, params.cwd.as_deref()) {
            Ok(p) => p,
            Err(e) => {
                self.push_audit(&exec_id, &tool, &audit_summary, None, "refused");
                return exec_err(ERR_EXEC_FAILED, e);
            }
        };

        let timeout_s = params
            .timeout_s
            .unwrap_or(DEFAULT_TIMEOUT_SECS)
            .clamp(1, MAX_TIMEOUT_SECS);

        let mut cmd = Command::new(&shell_path);
        cmd.env_clear();
        for (k, v) in safe_env_pairs(&self.home) {
            cmd.env(k, v);
        }
        if params.login {
            cmd.arg("-l");
        }
        cmd.arg("-c").arg(&params.command);
        cmd.current_dir(&cwd_path);
        cmd.stdin(if params.stdin.is_some() { Stdio::piped() } else { Stdio::null() });
        cmd.stdout(Stdio::piped());
        cmd.stderr(Stdio::piped());

        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            unsafe {
                cmd.pre_exec(|| {
                    if libc::setsid() == -1 {
                        return Err(std::io::Error::last_os_error());
                    }
                    Ok(())
                });
            }
        }
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW);
        }

        let mut child = match cmd.spawn() {
            Ok(c) => c,
            Err(e) => {
                self.push_audit(&exec_id, &tool, &audit_summary, None, "spawn_failed");
                return exec_err(ERR_EXEC_FAILED, format!("could not start command: {e}"));
            }
        };

        #[cfg(windows)]
        let job = win_job::WinJob::attach(&child).map(Arc::new);

        let handle = RunningHandle {
            cancel_flag: Arc::clone(&cancel_flag),
            #[cfg(unix)]
            pid: child.id(),
            #[cfg(windows)]
            job,
        };

        {
            let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
            if guard.mode == DeviceMode::Off || cancel_flag.load(Ordering::SeqCst) {
                drop(guard);
                handle.kill_tree();
                let _ = child.kill();
                let _ = child.wait();
                self.push_audit(&exec_id, &tool, &audit_summary, None, "revoked");
                return exec_err(ERR_REFUSED, "execution cancelled");
            }
            guard.running.insert(exec_id.clone(), RunningSlot::Active(handle.clone()));
        }

        // Write optional stdin on a dedicated thread so large stdin cannot deadlock stdout/stderr.
        let stdin_thread = if let (Some(data), Some(mut child_stdin)) = (params.stdin, child.stdin.take()) {
            Some(thread::spawn(move || {
                let _ = child_stdin.write_all(data.as_bytes());
                let _ = child_stdin.flush();
            }))
        } else {
            None
        };

        let tail = Arc::new(Mutex::new(TailBuffer::new(MAX_OUTPUT_BYTES)));
        let stdout_thread = child.stdout.take().map(|out| {
            let buf = Arc::clone(&tail);
            thread::spawn(move || drain_pipe(out, buf))
        });
        let stderr_thread = child.stderr.take().map(|err| {
            let buf = Arc::clone(&tail);
            thread::spawn(move || drain_pipe(err, buf))
        });

        let deadline = Instant::now() + Duration::from_secs(timeout_s);
        let mut timed_out = false;
        let mut cancelled = false;
        let exit_code: i32;

        loop {
            match child.try_wait() {
                Ok(Some(status)) => {
                    if cancel_flag.load(Ordering::SeqCst) {
                        cancelled = true;
                    }
                    exit_code = status.code().unwrap_or(-1);
                    break;
                }
                Ok(None) => {
                    if cancel_flag.load(Ordering::SeqCst) {
                        cancelled = true;
                        handle.kill_tree();
                        let _ = child.kill();
                        exit_code = child.wait().ok().and_then(|s| s.code()).unwrap_or(-1);
                        break;
                    }
                    if Instant::now() >= deadline {
                        timed_out = true;
                        handle.kill_tree();
                        let _ = child.kill();
                        exit_code = child.wait().ok().and_then(|s| s.code()).unwrap_or(124);
                        break;
                    }
                    thread::sleep(Duration::from_millis(20));
                }
                Err(_) => {
                    handle.kill_tree();
                    let _ = child.kill();
                    let _ = child.wait();
                    exit_code = -1;
                    break;
                }
            }
        }

        // Always terminate any lingering background descendants in the process group / Win32 Job
        // Object so `(sleep 300 &)` cannot hold stdout/stderr pipes open past shell exit or bypass
        // timeout_s / cancel_exec / revoke_all.
        handle.kill_tree();

        if let Some(t) = stdin_thread {
            let _ = t.join();
        }
        if let Some(t) = stdout_thread {
            let _ = t.join();
        }
        if let Some(t) = stderr_thread {
            let _ = t.join();
        }

        // `_slot_guard` drops here (after pipes are drained & tree is dead) removing `exec_id`.

        let (mut output, truncated) = match Arc::try_unwrap(tail) {
            Ok(m) => m.into_inner().unwrap_or_else(|e| e.into_inner()).into_string(),
            Err(arc) => {
                let guard = arc.lock().unwrap_or_else(|e| e.into_inner());
                let raw: Vec<u8> = guard.bytes.iter().copied().collect();
                (String::from_utf8_lossy(&raw).into_owned(), guard.truncated)
            }
        };

        if cancelled {
            self.push_audit(&exec_id, &tool, &audit_summary, Some(exit_code), "cancelled");
            return exec_err(ERR_REFUSED, "execution cancelled");
        }
        if timed_out {
            if !output.is_empty() && !output.ends_with('\n') {
                output.push('\n');
            }
            output.push_str(&format!("[timed out after {timeout_s}s]"));
            self.push_audit(&exec_id, &tool, &audit_summary, Some(124), "timeout");
            return ExecResult {
                ok: true,
                output: Some(output),
                exit_code: Some(124),
                truncated: Some(truncated),
                error: None,
            };
        }

        self.push_audit(
            &exec_id,
            &tool,
            &audit_summary,
            Some(exit_code),
            if exit_code == 0 { "ok" } else { "nonzero" },
        );
        ExecResult {
            ok: true,
            output: Some(output),
            exit_code: Some(exit_code),
            truncated: Some(truncated),
            error: None,
        }
    }

    fn push_audit(&self, exec_id: &str, tool: &str, summary: &str, exit_code: Option<i32>, outcome: &str) {
        let mut guard = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let at_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0);
        guard.audit.push_front(AuditEntry {
            at_ms,
            exec_id: truncate_chars(exec_id, 64),
            tool: truncate_chars(tool, 64),
            // Mask BEFORE truncating so partially chopped tokens never slip past regex length floors.
            summary: truncate_chars(&mask_secrets(summary), MAX_SUMMARY_LEN),
            exit_code,
            outcome: outcome.to_string(),
        });
        while guard.audit.len() > MAX_AUDIT_ENTRIES {
            guard.audit.pop_back();
        }
    }

    fn snapshot_locked(&self, guard: &Inner) -> DeviceStateSnapshot {
        let now = Instant::now();
        let shell_path = detect_shell_path();
        let shell_available = shell_path.is_some();
        let shell_label = shell_path
            .as_ref()
            .map(|p| p.to_string_lossy().into_owned())
            .unwrap_or_default();

        let declaration = build_declaration(
            &guard.device_id,
            guard.mode,
            &self.home,
            &shell_label,
            shell_available,
            &self.app_version,
        );

        let mut grants: Vec<GrantInfo> = guard
            .grants
            .iter()
            .filter(|(_, g)| g.expires_at > now)
            .map(|(tok, g)| GrantInfo {
                id_prefix: tok.chars().take(8).collect(),
                scope: g.scope,
                session_key: g.session_key.clone(),
                tool: g.tool.clone(),
                summary: g.summary.clone(),
                expires_in_s: g.expires_at.saturating_duration_since(now).as_secs(),
            })
            .collect();
        grants.sort_by(|a, b| b.expires_in_s.cmp(&a.expires_in_s));

        DeviceStateSnapshot {
            device_id: guard.device_id.clone(),
            mode: guard.mode,
            shell_available,
            shell: shell_label,
            declaration,
            grants,
            running_count: guard.running.len(),
            audit: guard.audit.iter().cloned().collect(),
        }
    }
}

fn exec_err(code: i32, message: impl Into<String>) -> ExecResult {
    ExecResult {
        ok: false,
        output: None,
        exit_code: None,
        truncated: None,
        error: Some(DeviceRpcError::new(code, message)),
    }
}

fn drain_pipe<R: Read>(mut reader: R, tail: Arc<Mutex<TailBuffer>>) {
    let mut chunk = [0u8; 4096];
    loop {
        match reader.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                if let Ok(mut guard) = tail.lock() {
                    guard.push(&chunk[..n]);
                }
            }
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
            Err(_) => break,
        }
    }
}

fn purge_expired(grants: &mut HashMap<String, GrantRecord>, now: Instant) {
    grants.retain(|_, g| g.expires_at > now);
}

fn detect_hostname() -> String {
    #[cfg(unix)]
    {
        let mut buf = [0u8; 256];
        let rc = unsafe { libc::gethostname(buf.as_mut_ptr().cast::<libc::c_char>(), buf.len() - 1) };
        if rc == 0 {
            let end = buf.iter().position(|&b| b == 0).unwrap_or(buf.len());
            if let Ok(s) = std::str::from_utf8(&buf[..end]) {
                let trimmed = s.trim();
                if !trimmed.is_empty() {
                    return trimmed.to_string();
                }
            }
        }
    }
    std::env::var("HOSTNAME")
        .or_else(|_| std::env::var("COMPUTERNAME"))
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "this-computer".to_string())
}

fn build_declaration(
    device_id: &str,
    mode: DeviceMode,
    home: &Path,
    shell_label: &str,
    shell_available: bool,
    app_version: &str,
) -> DeviceDeclaration {
    if mode == DeviceMode::Off {
        return DeviceDeclaration::Off(DeviceOffDescriptor {
            device_id: device_id.to_string(),
            mode: DeviceMode::Off,
        });
    }
    let os_name = match std::env::consts::OS {
        "macos" => "macos",
        "windows" => "windows",
        _ => "linux",
    };
    let os_version = format!("{} ({})", os_name, std::env::consts::ARCH);
    let hostname = detect_hostname();
    let username = std::env::var("USER")
        .or_else(|_| std::env::var("USERNAME"))
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "user".to_string());
    let home_str = home.to_string_lossy().into_owned();
    let temp_dir = std::env::temp_dir().to_string_lossy().into_owned();

    DeviceDeclaration::Active(DeviceActiveDescriptor {
        device_id: device_id.to_string(),
        mode,
        os: os_name.to_string(),
        os_version: truncate_chars(&os_version, 128),
        arch: truncate_chars(std::env::consts::ARCH, 32),
        hostname: truncate_chars(&hostname, 128),
        username: truncate_chars(&username, 128),
        home: truncate_chars(&home_str, 512),
        shell: truncate_chars(shell_label, 128),
        shell_available,
        cwd: truncate_chars(&home_str, 512),
        temp_dir: truncate_chars(&temp_dir, 512),
        computer_use: false,
        app_version: truncate_chars(app_version, 64),
    })
}

pub(crate) fn is_secret_env_key(key: &str) -> bool {
    let upper = key.to_ascii_uppercase();
    const SUFFIXES: &[&str] = &["_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_CREDENTIAL", "_CREDENTIALS", "PRIVATE_KEY"];
    const PREFIXES: &[&str] = &[
        "AWS_",
        "GITHUB_",
        "GH_",
        "ANTHROPIC_",
        "OPENAI_",
        "NOUS_",
        "HERMES_",
        "OMHER_",
        "SLACK_",
        "DISCORD_",
        "TELEGRAM_",
    ];
    const EXACT: &[&str] = &["DATABASE_URL", "REDIS_URL"];
    EXACT.contains(&upper.as_str())
        || SUFFIXES.iter().any(|s| upper.ends_with(s) || upper.contains("PRIVATE_KEY"))
        || PREFIXES.iter().any(|p| upper.starts_with(p))
}

/// Build the sanitized allowlist environment for `device.exec`.
/// Inside a Linux AppImage (`APPIMAGE` + `APPDIR` set), applies `crate::appimage::host_env_edits`
/// ONLY to the allowlisted variables so `$APPDIR` paths are stripped without ever re-injecting
/// non-allowlisted parent environment variables.
pub(crate) fn safe_env_pairs(home: &Path) -> Vec<(String, String)> {
    let appdir = if std::env::var_os("APPIMAGE").is_some() {
        std::env::var_os("APPDIR")
    } else {
        None
    };
    // `vars()` panics on a name or value that is not text; such a pair is left out
    let vars = std::env::vars_os().filter_map(|(k, v)| Some((k.into_string().ok()?, v.into_string().ok()?)));
    safe_env_pairs_from(vars, home, appdir.as_deref())
}

pub(crate) fn safe_env_pairs_from<I>(vars: I, home: &Path, appdir: Option<&std::ffi::OsStr>) -> Vec<(String, String)>
where
    I: IntoIterator<Item = (String, String)>,
{
    let mut out: Vec<(String, String)> = Vec::new();
    for (k, v) in vars {
        let allowed = SAFE_ENV_KEYS.iter().any(|a| k.eq_ignore_ascii_case(a));
        if allowed && !is_secret_env_key(&k) {
            out.push((k, v));
        }
    }
    if let Some(dir) = appdir {
        let edits = crate::appimage::host_env_edits(
            out.iter().map(|(k, v)| (OsString::from(k), OsString::from(v))),
            dir,
        );
        for (ek, ev) in edits {
            let ek_str = ek.to_string_lossy();
            if let Some(pos) = out.iter().position(|(k, _)| k.eq_ignore_ascii_case(&ek_str)) {
                match ev {
                    Some(kept) => out[pos].1 = kept.to_string_lossy().into_owned(),
                    None => {
                        out.remove(pos);
                    }
                }
            }
        }
    }
    if !out.iter().any(|(k, _)| k.eq_ignore_ascii_case("HOME")) {
        out.push(("HOME".to_string(), home.to_string_lossy().into_owned()));
    }
    if !out.iter().any(|(k, _)| k.eq_ignore_ascii_case("TERM")) {
        out.push(("TERM".to_string(), "dumb".to_string()));
    }
    out
}

fn detect_shell_path() -> Option<PathBuf> {
    #[cfg(unix)]
    {
        for candidate in ["/bin/bash", "/usr/bin/bash", "/bin/sh"] {
            let p = PathBuf::from(candidate);
            if p.is_file() {
                return Some(p);
            }
        }
        None
    }
    #[cfg(windows)]
    {
        let mut candidates = vec![
            PathBuf::from(r"C:\Program Files\Git\bin\bash.exe"),
            PathBuf::from(r"C:\Program Files (x86)\Git\bin\bash.exe"),
        ];
        if let Some(pf) = std::env::var_os("ProgramFiles") {
            candidates.push(PathBuf::from(pf).join("Git").join("bin").join("bash.exe"));
        }
        if let Some(path_var) = std::env::var_os("PATH") {
            for dir in std::env::split_paths(&path_var) {
                candidates.push(dir.join("bash.exe"));
            }
        }
        candidates.into_iter().find(|p| p.is_file())
    }
}

fn resolve_cwd(home: &Path, requested: Option<&str>) -> Result<PathBuf, String> {
    let Some(raw) = requested.map(str::trim).filter(|s| !s.is_empty()) else {
        return Ok(home.to_path_buf());
    };
    if raw.len() > 4096 || raw.contains('\0') {
        return Err("invalid cwd".into());
    }
    let p = if raw == "~" {
        home.to_path_buf()
    } else if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        home.join(rest)
    } else {
        let candidate = PathBuf::from(raw);
        if candidate.is_absolute() {
            candidate
        } else {
            home.join(candidate)
        }
    };
    if !p.is_dir() {
        return Err("cwd does not exist or is not a directory".into());
    }
    Ok(p)
}

fn omher_dir(home: &Path) -> Result<PathBuf, String> {
    let dir = home.join(OMHER_DIR);
    if let Ok(meta) = fs::symlink_metadata(&dir) {
        if meta.file_type().is_symlink() {
            return Err("refusing symlinked ~/.omher directory".into());
        }
        if !meta.is_dir() {
            return Err("~/.omher exists and is not a directory".into());
        }
    }
    Ok(dir)
}

fn ensure_omher_dir(home: &Path) -> Result<PathBuf, String> {
    let dir = omher_dir(home)?;
    if !dir.exists() {
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(&dir)
                .map_err(|e| format!("could not create ~/.omher: {e}"))?;
        }
        #[cfg(not(unix))]
        {
            fs::create_dir_all(&dir).map_err(|e| format!("could not create ~/.omher: {e}"))?;
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(&dir, fs::Permissions::from_mode(0o700));
    }
    // Re-check after creation in case of race.
    omher_dir(home)
}

fn refuse_symlink_file(path: &Path) -> Result<(), String> {
    if let Ok(meta) = fs::symlink_metadata(path) {
        if meta.file_type().is_symlink() {
            return Err(format!("refusing symlinked file {}", path.display()));
        }
    }
    Ok(())
}

/// Read a private config/id file refusing symlinks atomically (`O_NOFOLLOW` on Unix).
fn read_private_file(path: &Path) -> Result<Option<String>, String> {
    refuse_symlink_file(path)?;
    #[cfg(unix)]
    let open_res = {
        use std::os::unix::fs::OpenOptionsExt;
        fs::OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW)
            .open(path)
    };
    #[cfg(not(unix))]
    let open_res = fs::OpenOptions::new().read(true).open(path);

    let mut file = match open_res {
        Ok(f) => f,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("could not open {}: {e}", path.display())),
    };
    let meta = file.metadata().map_err(|e| format!("could not stat {}: {e}", path.display()))?;
    if !meta.is_file() {
        return Err(format!("refusing non-regular file {}", path.display()));
    }
    let mut out = String::new();
    file.read_to_string(&mut out)
        .map_err(|e| format!("could not read {}: {e}", path.display()))?;
    Ok(Some(out))
}

fn atomic_write_private(home: &Path, filename: &str, bytes: &[u8]) -> Result<(), String> {
    let dir = ensure_omher_dir(home)?;
    let target = dir.join(filename);
    refuse_symlink_file(&target)?;
    let suffix = random_hex(8).map_err(|e| format!("random failed: {e}"))?;
    let tmp = dir.join(format!(".{filename}.tmp.{suffix}"));

    #[cfg(unix)]
    let mut file = {
        use std::os::unix::fs::OpenOptionsExt;
        fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&tmp)
            .map_err(|e| format!("could not create temp file: {e}"))?
    };
    #[cfg(not(unix))]
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&tmp)
        .map_err(|e| format!("could not create temp file: {e}"))?;

    if let Err(e) = file.write_all(bytes).and_then(|_| file.sync_all()) {
        let _ = fs::remove_file(&tmp);
        return Err(format!("could not write {filename}: {e}"));
    }
    drop(file);
    refuse_symlink_file(&target)?;
    if let Err(e) = fs::rename(&tmp, &target) {
        let _ = fs::remove_file(&tmp);
        return Err(format!("could not save {filename}: {e}"));
    }
    Ok(())
}

fn valid_device_id(id: &str) -> bool {
    (8..=64).contains(&id.len())
        && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

pub(crate) fn load_or_create_device_id(home: &Path) -> Result<String, String> {
    let dir = omher_dir(home)?;
    let path = dir.join(DEVICE_ID_FILE);
    if let Some(raw) = read_private_file(&path)? {
        let trimmed = raw.trim();
        if valid_device_id(trimmed) {
            return Ok(trimmed.to_string());
        }
    }
    let fresh = format!("omher_{}", random_hex(12).map_err(|e| format!("random failed: {e}"))?);
    atomic_write_private(home, DEVICE_ID_FILE, format!("{fresh}\n").as_bytes())?;
    Ok(fresh)
}

fn fallback_ephemeral_device_id() -> String {
    match random_hex(12) {
        Ok(h) => format!("omher_{h}"),
        Err(_) => format!("omher_{:016x}", std::process::id()),
    }
}

pub(crate) fn load_mode(home: &Path) -> Result<DeviceMode, String> {
    let dir = omher_dir(home)?;
    let path = dir.join(CONFIG_FILE);
    let Some(raw) = read_private_file(&path)? else {
        return Ok(DeviceMode::Off);
    };
    let parsed: PersistedConfig = serde_json::from_str(&raw).unwrap_or(PersistedConfig { mode: DeviceMode::Off });
    Ok(parsed.mode)
}

pub(crate) fn save_mode(home: &Path, mode: DeviceMode) -> Result<(), String> {
    let body = serde_json::to_vec_pretty(&PersistedConfig { mode })
        .map_err(|e| format!("could not serialize config: {e}"))?;
    atomic_write_private(home, CONFIG_FILE, &body)
}

fn random_hex(n_bytes: usize) -> Result<String, String> {
    let mut buf = vec![0u8; n_bytes];
    getrandom::fill(&mut buf).map_err(|e| e.to_string())?;
    let mut out = String::with_capacity(n_bytes * 2);
    for b in buf {
        out.push_str(&format!("{b:02x}"));
    }
    Ok(out)
}

fn truncate_chars(s: &str, max: usize) -> String {
    s.chars().take(max).collect()
}

fn secret_regexes() -> &'static [(Regex, &'static str)] {
    static PATTERNS: OnceLock<Vec<(Regex, &'static str)>> = OnceLock::new();
    PATTERNS.get_or_init(|| {
        [
            (r"(?i)\b(bearer\s+)[A-Za-z0-9._\-]{8,}", "${1}***"),
            (
                r#"(?i)\b([A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)[A-Z0-9_]*=)(?:"[^"]*"|'[^']*'|[^\s'"]+)"#,
                "${1}***",
            ),
            (r"(https?://)[^:\s/@]+:[^@\s/]+@", "${1}***:***@"),
            (
                r"\b(sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{12,}|gho_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b",
                "***",
            ),
        ]
        .into_iter()
        .filter_map(|(pat, rep)| Regex::new(pat).ok().map(|re| (re, rep)))
        .collect()
    })
}

pub(crate) fn mask_secrets(text: &str) -> String {
    let mut masked = text.to_string();
    for (re, rep) in secret_regexes() {
        masked = re.replace_all(&masked, *rep).into_owned();
    }
    masked
}

// ── Tauri commands ───────────────────────────────────────────────────────────────────────────

#[tauri::command]
pub async fn user_device_state(
    device: tauri::State<'_, Arc<UserDevice>>,
) -> Result<DeviceStateSnapshot, String> {
    Ok(device.state())
}

#[tauri::command]
pub async fn user_device_set_mode(
    device: tauri::State<'_, Arc<UserDevice>>,
    mode: DeviceMode,
) -> Result<DeviceStateSnapshot, String> {
    let dev = Arc::clone(&device);
    tauri::async_runtime::spawn_blocking(move || dev.set_mode(mode))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
pub async fn user_device_mint_grant(
    device: tauri::State<'_, Arc<UserDevice>>,
    device_id: String,
    scope: GrantScope,
    session_key: Option<String>,
    tool: String,
    summary: String,
) -> Result<MintGrantResult, String> {
    Ok(device.mint_grant(&device_id, scope, session_key, &tool, &summary))
}

#[tauri::command]
pub async fn user_device_exec(
    device: tauri::State<'_, Arc<UserDevice>>,
    params: ExecParams,
) -> Result<ExecResult, String> {
    let dev = Arc::clone(&device);
    tauri::async_runtime::spawn_blocking(move || dev.run_exec(params))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn user_device_cancel(
    device: tauri::State<'_, Arc<UserDevice>>,
    device_id: String,
    exec_id: String,
) -> Result<CancelResult, String> {
    Ok(device.cancel_exec(&device_id, &exec_id))
}

#[tauri::command]
pub async fn user_device_release(
    device: tauri::State<'_, Arc<UserDevice>>,
    device_id: String,
    grant: String,
) -> Result<ReleaseResult, String> {
    Ok(device.release_grant(&device_id, &grant))
}

#[tauri::command]
pub async fn user_device_revoke_all(
    device: tauri::State<'_, Arc<UserDevice>>,
) -> Result<DeviceStateSnapshot, String> {
    let dev = Arc::clone(&device);
    tauri::async_runtime::spawn_blocking(move || dev.revoke_all())
        .await
        .map_err(|e| e.to_string())?
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_home(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "omher-user-device-{tag}-{}-{}",
            std::process::id(),
            random_hex(4).unwrap()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn default_mode_is_off_and_off_declaration_leaks_zero_machine_facts() {
        let home = temp_home("default-off");
        let dev = UserDevice::new(home.clone(), "1.2.8");
        let st = dev.state();
        assert_eq!(st.mode, DeviceMode::Off);
        assert!(valid_device_id(&st.device_id));
        let json = serde_json::to_value(&st.declaration).unwrap();
        assert_eq!(json.as_object().unwrap().len(), 2);
        assert_eq!(json["mode"], "off");
        assert_eq!(json["device_id"], st.device_id);
        assert!(json.get("hostname").is_none());
        assert!(json.get("username").is_none());
        assert!(json.get("home").is_none());

        let mint = dev.mint_grant(&st.device_id, GrantScope::Once, None, "terminal", "echo hi");
        assert!(!mint.ok);
        assert_eq!(mint.error.unwrap().code, ERR_REFUSED);

        let exec = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e1".into(),
            grant: "fake".into(),
            command: "echo hi".into(),
            login: false,
            timeout_s: Some(5),
            stdin: None,
            cwd: None,
            session_key: None,
        });
        assert!(!exec.ok);
        assert_eq!(exec.error.unwrap().code, ERR_REFUSED);
        let _ = fs::remove_dir_all(home);
    }

    #[test]
    fn wrong_device_id_returns_4404_across_all_operations() {
        let home = temp_home("wrong-id");
        let dev = UserDevice::new(home.clone(), "1.2.8");
        dev.set_mode(DeviceMode::Ask).unwrap();

        let mint = dev.mint_grant("other_device_1234", GrantScope::Once, None, "terminal", "ls");
        assert!(!mint.ok);
        assert_eq!(mint.error.unwrap().code, ERR_WRONG_DEVICE);

        let exec = dev.run_exec(ExecParams {
            device_id: "other_device_1234".into(),
            exec_id: "e1".into(),
            grant: "tok".into(),
            command: "echo hi".into(),
            login: false,
            timeout_s: Some(5),
            stdin: None,
            cwd: None,
            session_key: None,
        });
        assert!(!exec.ok);
        assert_eq!(exec.error.unwrap().code, ERR_WRONG_DEVICE);

        let cancel = dev.cancel_exec("other_device_1234", "e1");
        assert!(!cancel.ok);
        assert_eq!(cancel.error.unwrap().code, ERR_WRONG_DEVICE);

        let release = dev.release_grant("other_device_1234", "tok");
        assert!(!release.ok);
        assert_eq!(release.error.unwrap().code, ERR_WRONG_DEVICE);
        let _ = fs::remove_dir_all(home);
    }

    #[test]
    fn once_grant_enforces_session_key_cannot_replay_and_strips_secret_env() {
        let home = temp_home("once-exec");
        let dev = UserDevice::new(home.clone(), "1.2.8");
        let st = dev.set_mode(DeviceMode::Ask).unwrap();
        let mint = dev.mint_grant(
            &st.device_id,
            GrantScope::Once,
            Some("chat-1".into()),
            "terminal",
            "initial summary",
        );
        assert!(mint.ok);
        let grant = mint.grant.unwrap();

        // Wrong session_key refused even for Once grants without consuming it.
        let wrong_sess = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e-once-wrong".into(),
            grant: grant.clone(),
            command: "echo wrong".into(),
            login: false,
            timeout_s: Some(5),
            stdin: None,
            cwd: None,
            session_key: Some("chat-2".into()),
        });
        assert!(!wrong_sess.ok);
        assert_eq!(wrong_sess.error.unwrap().code, ERR_REFUSED);

        std::env::set_var("OMHER_TEST_SECRET_API_KEY", "super-secret-value-999");
        std::env::set_var("OPENAI_API_KEY", "sk-test-1234567890abcdef");
        let res = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e-once-1".into(),
            grant: grant.clone(),
            command: "printf 'hi:%s:%s' \"$OMHER_TEST_SECRET_API_KEY\" \"$OPENAI_API_KEY\"".into(),
            login: false,
            timeout_s: Some(10),
            stdin: None,
            cwd: Some(home.to_string_lossy().into_owned()),
            session_key: Some("chat-1".into()),
        });
        assert!(res.ok, "expected ok, got {:?}", res.error);
        assert_eq!(res.exit_code, Some(0));
        assert_eq!(res.output.as_deref(), Some("hi::"));
        assert_eq!(res.truncated, Some(false));

        // Audit logs the actual executed command, not the initial grant summary.
        let audit = &dev.state().audit;
        assert_eq!(audit[0].exec_id, "e-once-1");
        assert!(audit[0].summary.contains("printf"));

        // Replaying the same once-grant MUST be refused with 4403.
        let replay = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e-once-2".into(),
            grant,
            command: "echo replay".into(),
            login: false,
            timeout_s: Some(10),
            stdin: None,
            cwd: None,
            session_key: Some("chat-1".into()),
        });
        assert!(!replay.ok);
        assert_eq!(replay.error.unwrap().code, ERR_REFUSED);
        let _ = fs::remove_dir_all(home);
    }

    #[test]
    fn session_grant_requires_session_key_enforces_it_and_drops_on_mode_change() {
        let home = temp_home("session-grant");
        let dev = UserDevice::new(home.clone(), "1.2.8");
        let st = dev.set_mode(DeviceMode::Ask).unwrap();

        // Session grant without session_key MUST be refused (no wildcard grants).
        let wildcard = dev.mint_grant(&st.device_id, GrantScope::Session, None, "terminal", "wildcard");
        assert!(!wildcard.ok);
        assert_eq!(wildcard.error.unwrap().code, ERR_REFUSED);

        let mint = dev.mint_grant(
            &st.device_id,
            GrantScope::Session,
            Some("chat-A".into()),
            "terminal",
            "allow chat A",
        );
        let grant = mint.grant.unwrap();

        // Wrong session key refused with 4403.
        let wrong = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e-s-wrong".into(),
            grant: grant.clone(),
            command: "echo no".into(),
            login: false,
            timeout_s: Some(5),
            stdin: None,
            cwd: None,
            session_key: Some("chat-B".into()),
        });
        assert!(!wrong.ok);
        assert_eq!(wrong.error.unwrap().code, ERR_REFUSED);

        // Matching session key works twice, and audit records EACH actual command.
        for (eid, cmd) in [("e-s-1", "echo first-cmd"), ("e-s-2", "echo second-cmd")] {
            let ok = dev.run_exec(ExecParams {
                device_id: st.device_id.clone(),
                exec_id: eid.into(),
                grant: grant.clone(),
                command: cmd.into(),
                login: false,
                timeout_s: Some(5),
                stdin: None,
                cwd: None,
                session_key: Some("chat-A".into()),
            });
            assert!(ok.ok);
        }
        let audit = dev.state().audit;
        assert!(audit[0].summary.contains("second-cmd"));
        assert!(audit[1].summary.contains("first-cmd"));

        // Changing mode drops all grants immediately.
        dev.set_mode(DeviceMode::Always).unwrap();
        assert!(dev.state().grants.is_empty());
        let after = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e-s-3".into(),
            grant,
            command: "echo stale".into(),
            login: false,
            timeout_s: Some(5),
            stdin: None,
            cwd: None,
            session_key: Some("chat-A".into()),
        });
        assert!(!after.ok);
        assert_eq!(after.error.unwrap().code, ERR_REFUSED);
        let _ = fs::remove_dir_all(home);
    }

    #[test]
    fn cancel_revoke_all_and_background_descendants_never_hang() {
        let home = temp_home("cancel-tree");
        let dev = Arc::new(UserDevice::new(home.clone(), "1.2.8"));
        let st = dev.set_mode(DeviceMode::Always).unwrap();
        let grant = dev
            .mint_grant(&st.device_id, GrantScope::Session, Some("chat-bg".into()), "terminal", "sleep")
            .grant
            .unwrap();

        // Background descendant holding stdout pipe MUST NOT hang past shell exit.
        let started = Instant::now();
        let bg = dev.run_exec(ExecParams {
            device_id: st.device_id.clone(),
            exec_id: "e-bg".into(),
            grant: grant.clone(),
            command: "(sleep 30 &); echo done-fast".into(),
            login: false,
            timeout_s: Some(10),
            stdin: None,
            cwd: None,
            session_key: Some("chat-bg".into()),
        });
        assert!(bg.ok);
        assert!(bg.output.as_deref().unwrap_or("").contains("done-fast"));
        assert!(started.elapsed() < Duration::from_secs(5), "background descendant hung pipe");

        let dev_run = Arc::clone(&dev);
        let did = st.device_id.clone();
        let g1 = grant.clone();
        let runner = thread::spawn(move || {
            dev_run.run_exec(ExecParams {
                device_id: did,
                exec_id: "e-long".into(),
                grant: g1,
                command: "sleep 30".into(),
                login: false,
                timeout_s: Some(30),
                stdin: None,
                cwd: None,
                session_key: Some("chat-bg".into()),
            })
        });

        let wait_deadline = Instant::now() + Duration::from_secs(5);
        while dev.state().running_count == 0 && Instant::now() < wait_deadline {
            thread::sleep(Duration::from_millis(15));
        }
        assert_eq!(dev.state().running_count, 1);

        let c = dev.cancel_exec(&st.device_id, "e-long");
        assert!(c.ok);
        assert_eq!(c.cancelled, Some(true));

        let res = runner.join().unwrap();
        assert!(!res.ok);
        assert_eq!(res.error.unwrap().code, ERR_REFUSED);
        assert_eq!(dev.state().running_count, 0);

        // Now verify revoke_all sets mode=off, clears grants, and kills running exec.
        let dev_run2 = Arc::clone(&dev);
        let did2 = st.device_id.clone();
        let runner2 = thread::spawn(move || {
            dev_run2.run_exec(ExecParams {
                device_id: did2,
                exec_id: "e-revoke".into(),
                grant,
                command: "sleep 30".into(),
                login: false,
                timeout_s: Some(30),
                stdin: None,
                cwd: None,
                session_key: Some("chat-bg".into()),
            })
        });
        let wait_deadline2 = Instant::now() + Duration::from_secs(5);
        while dev.state().running_count == 0 && Instant::now() < wait_deadline2 {
            thread::sleep(Duration::from_millis(15));
        }
        let after = dev.revoke_all().unwrap();
        assert_eq!(after.mode, DeviceMode::Off);
        assert!(after.grants.is_empty());
        let res2 = runner2.join().unwrap();
        assert!(!res2.ok);
        assert_eq!(dev.state().running_count, 0);
        let _ = fs::remove_dir_all(home);
    }

    #[test]
    fn safe_env_strips_appdir_without_reinjecting_non_allowlisted_vars() {
        let home = temp_home("appimage-env");
        let vars = vec![
            ("PATH".to_string(), "/tmp/.mount_omher/usr/bin:/usr/bin:/bin".to_string()),
            ("LD_LIBRARY_PATH".to_string(), "/tmp/.mount_omher/usr/lib:/usr/lib".to_string()),
            ("OPENAI_API_KEY".to_string(), "sk-secret1234567890".to_string()),
        ];
        let pairs = safe_env_pairs_from(vars, &home, Some(std::ffi::OsStr::new("/tmp/.mount_omher")));
        let map: HashMap<String, String> = pairs.into_iter().collect();
        assert_eq!(map.get("PATH").map(String::as_str), Some("/usr/bin:/bin"));
        assert!(!map.contains_key("LD_LIBRARY_PATH"));
        assert!(!map.contains_key("OPENAI_API_KEY"));
        let _ = fs::remove_dir_all(home);
    }

    #[cfg(unix)]
    #[test]
    fn symlinked_config_and_device_id_are_refused() {
        use std::os::unix::fs::symlink;
        let home = temp_home("symlink");
        let omher = home.join(".omher");
        fs::create_dir_all(&omher).unwrap();
        let decoy = home.join("decoy");
        fs::write(&decoy, "decoy").unwrap();
        symlink(&decoy, omher.join(CONFIG_FILE)).unwrap();
        assert!(load_mode(&home).is_err());
        assert!(save_mode(&home, DeviceMode::Ask).is_err());

        let home2 = temp_home("symlink-dir");
        symlink(&decoy, home2.join(".omher")).unwrap();
        assert!(load_or_create_device_id(&home2).is_err());

        let _ = fs::remove_dir_all(home);
        let _ = fs::remove_dir_all(home2);
    }

    /// `run_exec` reserves the trimmed id, so Cancel finds it by the id as it was sent (#4060).
    #[test]
    fn cancel_finds_a_pending_exec_by_the_id_it_was_sent_with() {
        let home = temp_home("cancel-id");
        let dev = UserDevice::new(home.clone(), "1.2.8");
        let id = dev.state().device_id;
        for sent in ["job", " job "] {
            let flag = Arc::new(AtomicBool::new(false));
            dev.inner.lock().unwrap().running.insert("job".into(), RunningSlot::Pending(Arc::clone(&flag)));
            assert_eq!(dev.cancel_exec("other_device_1234", sent).error.unwrap().code, ERR_WRONG_DEVICE);
            assert_eq!(dev.cancel_exec(&id, " other ").cancelled, Some(false));
            assert!(!flag.load(Ordering::SeqCst));
            assert_eq!(dev.cancel_exec(&id, sent).cancelled, Some(true), "{sent:?}");
            assert!(flag.load(Ordering::SeqCst), "{sent:?}");
        }
        let _ = fs::remove_dir_all(home);
    }

    /// The test runs itself as a child, so the value that is not text is in that process's environment only (#4061).
    #[cfg(unix)]
    #[test]
    fn a_variable_that_is_not_text_is_left_out() {
        use std::os::unix::ffi::OsStrExt;
        if std::env::var_os("ENV_CASE").is_some() {
            let pairs = safe_env_pairs(Path::new("/h"));
            assert!(pairs.contains(&("TERM".into(), "test-term".into())));
            assert!(!pairs.iter().any(|(k, _)| k == "EXAMPLE" || k == "LANG" || k == "ENV_CASE"), "{pairs:?}");
            return;
        }
        let bad = std::ffi::OsStr::from_bytes(&[0xff]);
        let out = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "user_device::tests::a_variable_that_is_not_text_is_left_out", "--test-threads=1"])
            .env_clear()
            .envs([("ENV_CASE", "child"), ("TERM", "test-term")])
            .envs([("EXAMPLE", bad), ("LANG", bad)])
            .output()
            .unwrap();
        let log = String::from_utf8_lossy(&out.stdout);
        assert!(log.contains("running 1 test") && out.status.success(), "{log}");
    }

    #[test]
    fn tail_buffer_keeps_tail_and_marks_truncated() {
        let mut buf = TailBuffer::new(8);
        buf.push(b"01234");
        buf.push(b"56789abc");
        let (s, trunc) = buf.into_string();
        assert!(trunc);
        assert_eq!(s, "56789abc");
    }

    #[test]
    fn mask_secrets_redacts_tokens_quoted_env_and_url_basic_auth() {
        let line = "curl https://alice:hunter2@example.com -H 'Authorization: Bearer secret_token_123456' PASSWORD='my secret' OPENAI_API_KEY=\"sk-quoted\" sk-abcdefghijklmno";
        let masked = mask_secrets(line);
        assert!(!masked.contains("hunter2"), "{masked}");
        assert!(!masked.contains("secret_token_123456"), "{masked}");
        assert!(!masked.contains("my secret"), "{masked}");
        assert!(!masked.contains("sk-quoted"), "{masked}");
        assert!(!masked.contains("sk-abcdefghijklmno"), "{masked}");
    }
}
