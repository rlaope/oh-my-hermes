use std::process::{Child, ExitStatus};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

/// Observe a child without releasing its PID while exit and process-group cleanup are coordinated.
#[cfg(any(target_os = "linux", target_os = "macos"))]
pub(crate) fn exit_observed(pid: u32, block: bool) -> Option<bool> {
    let flags = libc::WEXITED | libc::WNOWAIT | if block { 0 } else { libc::WNOHANG };
    loop {
        // SAFETY: the initialized signal record remains valid for the call. A nonblocking wait
        // without an event leaves the signal number zero.
        let mut info: libc::siginfo_t = unsafe { std::mem::zeroed() };
        if unsafe { libc::waitid(libc::P_PID, pid as _, &mut info, flags) } == 0 {
            return Some(info.si_signo != 0);
        }
        if std::io::Error::last_os_error().kind() != std::io::ErrorKind::Interrupted {
            return None;
        }
    }
}

/// Every process a chat's program started, so closing the chat (or the start deadline) stops all of them, not only
/// the program itself. Unix: the program leads its own process group (`process_group(0)` in the chat's command), so
/// the group is killed. Windows has no process groups, and an npm agent runs as `cmd.exe /c <shim>.cmd`, which starts
/// `node.exe`: killing `cmd.exe` leaves node running. There the program goes into a Job Object that kills every
/// process in it when [`ProcessTree::kill`] ends it or the last handle closes (also when omher itself ends);
/// processes it starts later join the job on their own.
pub(crate) struct ProcessTree {
    #[cfg(unix)]
    pid: u32,
    #[cfg(windows)]
    job: job::Handle,
}

#[cfg(windows)]
unsafe impl Send for ProcessTree {}
#[cfg(windows)]
unsafe impl Sync for ProcessTree {}

impl ProcessTree {
    /// The tree of `child`, or `None` when the system refuses one (the caller then kills `child` alone).
    #[cfg(unix)]
    pub(crate) fn adopt(child: &std::process::Child) -> Option<ProcessTree> {
        Some(ProcessTree { pid: child.id() }).filter(|t| t.pid > 1)
    }

    #[cfg(windows)]
    pub(crate) fn adopt(child: &std::process::Child) -> Option<ProcessTree> {
        use std::os::windows::io::AsRawHandle;
        unsafe {
            let h = job::CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
            if h.is_null() {
                return None;
            }
            let tree = ProcessTree { job: h };
            let mut info: job::ExtendedLimits = std::mem::zeroed();
            info.basic.limit_flags = job::KILL_ON_JOB_CLOSE;
            let size = std::mem::size_of::<job::ExtendedLimits>() as u32;
            if job::SetInformationJobObject(h, job::EXTENDED_LIMIT_INFORMATION, &mut info as *mut _ as *mut _, size) == 0 {
                return None;
            }
            if job::AssignProcessToJobObject(h, child.as_raw_handle() as job::Handle) == 0 {
                return None;
            }
            Some(tree)
        }
    }

    /// Send SIGKILL to the group on Unix. Keep the leader unreaped until cleanup to prevent
    /// another group from reusing its ID. On Windows the job handle pins the target.
    pub(crate) fn kill(&self) {
        #[cfg(unix)]
        unsafe {
            libc::kill(-(self.pid as i32), libc::SIGKILL);
        }
        #[cfg(windows)]
        unsafe {
            job::TerminateJobObject(self.job, 1);
        }
    }

    /// Whether `child` has exited. On Linux and macOS it stays unreaped, so its ID still names its group.
    pub(crate) fn exited(child: &mut Child) -> std::io::Result<bool> {
        #[cfg(any(target_os = "linux", target_os = "macos"))]
        if let Some(done) = exit_observed(child.id(), false) {
            return Ok(done);
        }
        Ok(child.try_wait()?.is_some())
    }

    /// `child`'s status once it has exited. On Linux and macOS what it left in its group is killed first, while
    /// the unreaped leader still reserves the group's ID: never signal the group after this gave a status.
    pub(crate) fn reap(tree: Option<&ProcessTree>, child: &mut Child) -> std::io::Result<Option<ExitStatus>> {
        #[cfg(any(target_os = "linux", target_os = "macos"))]
        match (tree, exit_observed(child.id(), false)) {
            (_, Some(false)) => return Ok(None),
            (Some(tree), Some(true)) => tree.kill(),
            _ => {}
        }
        let status = child.try_wait()?;
        #[cfg(not(any(target_os = "linux", target_os = "macos")))]
        if let (Some(tree), Some(_)) = (tree, status) {
            tree.kill();
        }
        Ok(status)
    }
}

/// For a program one thread waits on while others may stop it: the waiter reaps here and the others signal through
/// [`while_unreaped`], each holding `child`, so no signal follows the reap.
pub(crate) fn watched_exit(tree: &Option<ProcessTree>, child: &Mutex<Child>, exited: &AtomicBool) -> Option<ExitStatus> {
    let mut child = child.lock().unwrap_or_else(|e| e.into_inner());
    let status = ProcessTree::reap(tree.as_ref(), &mut child).ok().flatten()?;
    exited.store(true, Ordering::SeqCst);
    Some(status)
}

pub(crate) fn while_unreaped(child: &Mutex<Child>, exited: &AtomicBool, signal: impl FnOnce(&mut Child)) {
    let mut child = child.lock().unwrap_or_else(|e| e.into_inner());
    if !exited.load(Ordering::SeqCst) {
        signal(&mut child);
    }
}

/// The whole tree of a watched program, or the program alone when the system gave no tree.
pub(crate) fn kill_watched(tree: &Option<ProcessTree>, child: &Mutex<Child>, exited: &AtomicBool) {
    while_unreaped(child, exited, |child| match tree {
        Some(tree) => tree.kill(),
        None => {
            let _ = child.kill();
        }
    });
}

#[cfg(windows)]
impl Drop for ProcessTree {
    fn drop(&mut self) {
        // kill-on-close: whatever is still in the job ends here
        unsafe {
            job::CloseHandle(self.job);
        }
    }
}

/// The kernel32 calls and structures [`ProcessTree`] uses (winnt.h layout, 64-bit).
#[cfg(windows)]
mod job {
    use std::ffi::c_void;

    pub type Handle = *mut c_void;
    pub const EXTENDED_LIMIT_INFORMATION: i32 = 9; // JobObjectExtendedLimitInformation
    pub const KILL_ON_JOB_CLOSE: u32 = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE

    #[repr(C)]
    pub struct BasicLimits {
        pub per_process_user_time_limit: i64,
        pub per_job_user_time_limit: i64,
        pub limit_flags: u32,
        pub minimum_working_set_size: usize,
        pub maximum_working_set_size: usize,
        pub active_process_limit: u32,
        pub affinity: usize,
        pub priority_class: u32,
        pub scheduling_class: u32,
    }

    #[repr(C)]
    pub struct ExtendedLimits {
        pub basic: BasicLimits,
        pub io: [u64; 6],
        pub process_memory_limit: usize,
        pub job_memory_limit: usize,
        pub peak_process_memory_used: usize,
        pub peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    extern "system" {
        pub fn CreateJobObjectW(attributes: *mut c_void, name: *const u16) -> Handle;
        pub fn SetInformationJobObject(job: Handle, class: i32, info: *mut c_void, length: u32) -> i32;
        pub fn AssignProcessToJobObject(job: Handle, process: Handle) -> i32;
        pub fn TerminateJobObject(job: Handle, exit_code: u32) -> i32;
        pub fn CloseHandle(handle: Handle) -> i32;
    }
}
