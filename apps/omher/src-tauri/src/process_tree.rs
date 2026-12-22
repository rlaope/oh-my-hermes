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
