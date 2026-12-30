//! Which agent CLI runs in the foreground of a terminal session, so the session's row can show that CLI's mark.
//!
//! The classification is pure ([`agent_for_exe`], [`agent_for_process`]) and reads the agent tables that decide
//! what omher starts (`sessions::AGENTS`, `sessions::LAYOUTS`, `acp_agents::ACP_LIST`) plus the few CLIs people run
//! themselves ([`OTHER_PROGRAMS`], [`OTHER_PACKAGES`]). [`Probe`] reads one process (unix: the terminal's foreground
//! process group leader; Windows: the session program's process tree, `outermost_agent`) with no shelling out; the
//! per-session poller is `Sessions::watch_foreground`. A shell, an unknown program, or a name that other programs share
//! outside a known install place is `None`: the row then shows the shell, never a wrong company's mark.

use std::path::Path;

use crate::acp_agents::ACP_LIST;
use crate::sessions::{holds, parts_of, AGENTS, LAYOUTS};

/// CLIs omher does not start itself but a person runs in a terminal: program name -> mark id (the ids of
/// src/ui/AgentIcon.tsx; `hermes` is Hermes Agent itself).
const OTHER_PROGRAMS: [(&str, &str); 5] = [("hermes", "hermes"), ("cursor-agent", "cursor"), ("amp", "amp"), ("goose", "goose"), ("aider", "aider")];

/// npm / bun packages of agents without a [`LAYOUTS`] row: `node_modules/<package>` in a program's real path.
const OTHER_PACKAGES: [(&str, &str); 8] = [
    ("@google/gemini-cli", "gemini"),
    ("@qwen-code/qwen-code", "qwen"),
    ("@moonshot-ai/kimi-code", "kimi"),
    ("@github/copilot", "copilot"),
    ("cline", "cline"),
    ("opencode-ai", "opencode"),
    ("@sourcegraph/amp", "amp"),
    ("@deepseek-ai/dsh", "dsh"),
];

/// Program names other programs share (Homebrew's `grok` regex tool, deepseek-bot's `dsh`, any `pi`): these count only
/// in a known install place ([`LAYOUTS`], [`OTHER_PACKAGES`], [`DSH_APP`]), never by name alone.
const SHARED_NAMES: [&str; 3] = ["grok", "pi", "dsh"];

/// DeepSeek Harness's own CLI lives inside its app.
const DSH_APP: &str = "DeepSeek Harness.app";

/// Programs that run a script named by an argument: the agent is then the script's (`node …/claude-code/cli.js`,
/// `python …/bin/omh`, `sh …/claude`). With no script argument (an interactive shell, a bare `node`) it is no agent.
fn is_interpreter(name: &str) -> bool {
    let n = name.to_ascii_lowercase();
    matches!(n.as_str(), "node" | "nodejs" | "bun" | "deno" | "sh" | "bash" | "zsh" | "dash" | "ksh" | "fish")
        || n.starts_with("python")
        || n.starts_with("pypy")
}

fn file_name(path: &str) -> &str {
    path.rsplit(['/', '\\']).next().unwrap_or(path)
}

/// A file name without the extension Windows or a script gives it (`claude.exe`, `codex.js`, `gemini.cmd`).
fn stem(name: &str) -> &str {
    for ext in [".exe", ".cmd", ".bat", ".js", ".mjs", ".cjs"] {
        let Some(cut) = name.len().checked_sub(ext.len()).filter(|c| *c > 0 && name.is_char_boundary(*c)) else { continue };
        if name[cut..].eq_ignore_ascii_case(ext) {
            return &name[..cut];
        }
    }
    name
}

fn by_name(name: &str) -> Option<&'static str> {
    if SHARED_NAMES.iter().any(|s| s.eq_ignore_ascii_case(name)) {
        return None;
    }
    let built_in = AGENTS.iter().map(|a| (a.program, a.id));
    let acp = ACP_LIST.iter().map(|e| (e.agent.program, e.agent.id));
    built_in.chain(acp).chain(OTHER_PROGRAMS).find(|(p, _)| p.eq_ignore_ascii_case(name)).map(|(_, id)| id)
}

fn by_place(path: &str) -> Option<&'static str> {
    let parts = parts_of(Path::new(path));
    let package = |pkg: &str| {
        let seq: Vec<&str> = std::iter::once("node_modules").chain(pkg.split('/')).collect();
        holds(&parts, &seq)
    };
    for l in &LAYOUTS {
        if l.packages.iter().any(|p| package(p)) || l.inside.iter().any(|seq| holds(&parts, seq)) {
            return Some(l.id);
        }
    }
    if let Some((_, id)) = OTHER_PACKAGES.iter().find(|(p, _)| package(p)) {
        return Some(id);
    }
    parts.iter().any(|p| p == DSH_APP).then_some("dsh")
}

/// The agent whose program `path` is (a file name or a path, either separator), or `None`: a shell, an interpreter,
/// anything unknown. A known install place wins over the name, so the native installers' versioned files
/// (`~/.local/share/claude/versions/2.1.3`, `~/.grok/bin/grok-1.0.4`) and npm packages' scripts
/// (`…/node_modules/@anthropic-ai/claude-code/cli.js`) are found too.
pub fn agent_for_exe(path: &str) -> Option<&'static str> {
    by_place(path).or_else(|| by_name(stem(file_name(path)))).or_else(|| agy_replaced(file_name(path)))
}

/// Antigravity CLI that updated itself while running: its self-update moves the running binary aside as
/// `agy.<digits>.old` and writes the new one at `agy` (seen with 1.5.20 on macOS: `~/.local/bin/agy.1795942766518808000.old`),
/// so the process keeps the old name. Only that exact form counts: `agy`, a dot, digits, `.old`.
fn agy_replaced(name: &str) -> Option<&'static str> {
    let digits = name.strip_prefix("agy.")?.strip_suffix(".old")?;
    (!digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit())).then_some("agy")
}

/// The script argument of an interpreter's command line `argv` (`argv[0]` is the program itself): the first argument
/// that is not an option (`deno run` skipped). `None` when `exe` is not an interpreter or runs no script.
pub fn script_of<'a>(exe: &str, argv: &[&'a str]) -> Option<&'a str> {
    let name = stem(file_name(exe));
    if !is_interpreter(name) {
        return None;
    }
    // `-c` / `-e` / `--eval` run command text, which is no script path
    let mut args = argv.iter().skip(1).copied().take_while(|a| !matches!(*a, "-c" | "-e" | "--eval" | "-p" | "--print")).filter(|a| !a.starts_with('-'));
    let first = args.next()?;
    if name.eq_ignore_ascii_case("deno") && first == "run" {
        return args.next();
    }
    Some(first)
}

/// The agent a process is: its program `exe` (its real path), else the script an interpreter runs, by the script's
/// real path (`real`, links followed: an npm bin link leads into the package) and then by its own path.
pub fn agent_for_process<R: Fn(&str) -> Option<String>>(exe: &str, argv: &[&str], real: R) -> Option<&'static str> {
    if let Some(a) = agent_for_exe(exe) {
        return Some(a);
    }
    let script = script_of(exe, argv)?;
    real(script).and_then(|r| agent_for_exe(&r)).or_else(|| agent_for_exe(script))
}

fn real_path(p: &str) -> Option<String> {
    std::fs::canonicalize(p).ok().map(|r| r.to_string_lossy().into_owned())
}

/// Shells by program name: a process that runs one of these is a shell, from whatever folder (`exec zsh` after a
/// Homebrew install, `exec bash`). Each gives a command it runs its own foreground process group (job control), which
/// is how its prompt is told from what it runs; elvish has none, so it counts only as the program a session started.
pub const SHELL_NAMES: [&str; 10] = ["sh", "bash", "zsh", "fish", "dash", "ksh", "tcsh", "csh", "nu", "xonsh"];

/// PowerShell by program name. On macOS and Linux it has no job control: a native program it runs (`vim`, `ssh`,
/// `sudo`) stays in its foreground process group, and its own in-process work (`Read-Host`) is no process at all, so
/// its prompt cannot be told from what it runs and it is never "the shell itself" (rule 11, review M2 of wave 4).
/// Windows tells a shell's front by its child processes, not by this name check, so it is unused there by design.
#[cfg_attr(not(unix), allow(dead_code))]
pub const NO_JOB_CONTROL: [&str; 2] = ["pwsh", "powershell"];

/// The shell a session started: its real path, and the name it was started by (`argv[0]`'s file name as spawned, which
/// a multi-call program such as busybox goes by).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShellProgram {
    pub path: std::path::PathBuf,
    pub name: String,
}

/// Whether `arg` tells a shell to run a command rather than read its prompt: `-c`, or a cluster of up to 8 short flags
/// of either case with a lower-case `c` in it (`-lc`, `-ic`, `-Cc`; bash's `-C` alone is noclobber), a long option
/// that starts with `--command` (`--command`, fish's `--command=…`, nu's `--commands`), or PowerShell's `-Command`,
/// `-EncodedCommand` and `-File`.
fn runs_a_command(arg: &str) -> bool {
    if let Some(long) = arg.strip_prefix("--") {
        return long.starts_with("command");
    }
    let Some(flags) = arg.strip_prefix('-') else { return false };
    let cluster = (1..=8).contains(&flags.len()) && flags.bytes().all(|b| b.is_ascii_alphabetic()) && flags.contains('c');
    cluster || ["command", "encodedcommand", "file"].iter().any(|w| flags.eq_ignore_ascii_case(w))
}

/// Whether `name` (a program's file name, or a login shell's `argv[0]` with its leading `-`) names a shell.
pub fn shell_by_name(name: &str) -> bool {
    let n = stem(name.strip_prefix('-').unwrap_or(name));
    SHELL_NAMES.iter().any(|s| s.eq_ignore_ascii_case(n))
}

/// Whether a process that runs `exe` with command line `argv` is a shell's prompt: the program it runs (the script an
/// interpreter runs, by its real path through `real`, else `exe`; the ` (deleted)` Linux adds to a file an update
/// replaced taken off) is a shell by name, or `shell.path`, the program the session started, while `argv[0]` (its
/// leading `-` taken off) names that program as it was started or a shell (busybox found by its path runs whichever
/// program `argv[0]` names: `vi` is no shell). A shell told to run a command (`-c`, `-lc`: [`runs_a_command`]) or
/// given a script is not at its prompt: any argument after the program (after the script, for an interpreter that runs
/// one) that is no option is taken for a script, whichever shell it is (`fish x.fish`, `tcsh x.csh`, `nu x.nu`), so an
/// option's value (`zsh -o vi`) reads as one too and fails closed. PowerShell ([`NO_JOB_CONTROL`]) never is, whether
/// the session started it or it took a shell's place.
pub fn is_shell_process<R: Fn(&str) -> Option<String>>(exe: &str, argv: &[&str], shell: &ShellProgram, real: R) -> bool {
    if argv.iter().skip(1).any(|a| runs_a_command(a)) {
        return false;
    }
    let exe = exe.strip_suffix(" (deleted)").unwrap_or(exe);
    let (program, rest) = match script_of(exe, argv) {
        Some(script) => {
            let after = argv.iter().skip(1).position(|a| *a == script).map_or(argv.len(), |i| i + 2);
            (real(script).unwrap_or_else(|| script.to_string()), &argv[after.min(argv.len())..])
        }
        None => (exe.to_string(), argv.get(1..).unwrap_or(&[])),
    };
    if rest.iter().any(|a| !a.starts_with('-')) || NO_JOB_CONTROL.iter().any(|s| s.eq_ignore_ascii_case(stem(file_name(&program)))) {
        return false;
    }
    if shell_by_name(file_name(&program)) {
        return true;
    }
    let arg0 = argv.first().map(|a| file_name(a.strip_prefix('-').unwrap_or(a)));
    Path::new(&program) == shell.path && arg0.is_some_and(|n| n == shell.name || shell_by_name(n))
}

// ---------------------------------------------------------------------------------------------
// Reading a process (no shelling out; buffers kept between ticks)
// ---------------------------------------------------------------------------------------------

/// Reads processes for one session's poller. The last answer is kept for the same process, program and command line,
/// so a steady foreground costs two small system calls a tick and no allocation.
#[derive(Default)]
pub struct Probe {
    pid: u32,
    exe: Vec<u8>,
    args: Vec<u8>,
    last: Option<&'static str>,
    /// unix: `args` is the command line read for `pid`; false when it was not read (a program that is no interpreter,
    /// unless `argv_always`) or the read failed
    #[cfg(unix)]
    argv_ok: bool,
    /// unix: read the command line of whatever program is in front, not only an interpreter's (a shell session, to
    /// tell its prompt from a command it was told to run: [`Probe::other`])
    #[cfg(unix)]
    pub argv_always: bool,
    /// Windows: the last look found a child process under the session's program ([`Probe::other`])
    #[cfg(windows)]
    child: bool,
    #[cfg(unix)]
    scratch: Vec<u8>,
    #[cfg(unix)]
    argv: ArgvClock,
}

/// An interpreter's command line read on every probe in the first [`ARGV_FRESH`] after its process is first seen
/// (`sh -c '…; exec ./claude'` changes it then), afterwards at most every [`ARGV_EVERY`]; at once again when the
/// program or the parent changes (an exec, a reused pid).
#[cfg(unix)]
const ARGV_FRESH: std::time::Duration = std::time::Duration::from_secs(2);
#[cfg(unix)]
const ARGV_EVERY: std::time::Duration = std::time::Duration::from_secs(5);

/// When [`Probe`] reads an interpreter's command line again.
#[cfg(unix)]
#[derive(Default)]
struct ArgvClock {
    /// (pid, parent pid, first seen, last read)
    seen: Option<(u32, u32, std::time::Instant, std::time::Instant)>,
}

#[cfg(unix)]
impl ArgvClock {
    /// Whether to read process `pid`'s argv `now`; `same_exe`: its program is the one the last probe saw. `ppid` 0 is
    /// a parent that could not be read this time (a loaded macOS can fail `proc_pidinfo` for a moment): not a change.
    fn due(&mut self, pid: u32, ppid: u32, same_exe: bool, now: std::time::Instant) -> bool {
        match &mut self.seen {
            Some((p, pp, first, last)) if *p == pid && (ppid == 0 || *pp == 0 || *pp == ppid) && same_exe => {
                // first seen while the parent could not be read: the first parent read is its parent
                if *pp == 0 {
                    *pp = ppid;
                }
                if now.saturating_duration_since(*first) < ARGV_FRESH || now.saturating_duration_since(*last) >= ARGV_EVERY {
                    *last = now;
                    return true;
                }
                false
            }
            _ => {
                self.seen = Some((pid, ppid, now, now));
                true
            }
        }
    }
}

#[cfg(unix)]
impl Probe {
    /// The agent process `pid` (the terminal's foreground process group leader) is, or `None`.
    pub fn agent(&mut self, pid: u32) -> Option<&'static str> {
        self.agent_at(pid, std::time::Instant::now(), &mut argv_bytes)
    }

    /// [`Probe::agent`] at `now`, reading command lines with `read` (a test counts the reads).
    fn agent_at(&mut self, pid: u32, now: std::time::Instant, read: &mut dyn FnMut(u32, &mut Vec<u8>) -> bool) -> Option<&'static str> {
        let mut exe = [0u8; 4096];
        let Some(n) = program_path(pid, &mut exe) else {
            self.pid = 0;
            return None;
        };
        let exe = &exe[..n];
        let exe_str = String::from_utf8_lossy(exe);
        let interp = is_interpreter(stem(file_name(&exe_str)));
        // an interpreter's command line can change under the same pid and program (`sh -c '…; exec ./claude'`): read
        // again while it is new, then every few seconds ([`ArgvClock`]); otherwise the one kept stands. A shell
        // session's probe reads any program's this way.
        let args_ok = if !interp && !self.argv_always {
            self.scratch.clear();
            false
        } else if self.argv.due(pid, parent_pid(pid), self.pid == pid && self.exe == exe, now) {
            read(pid, &mut self.scratch)
        } else {
            self.scratch.clone_from(&self.args);
            self.argv_ok
        };
        if self.pid == pid && self.exe == exe && self.args == self.scratch {
            self.argv_ok = args_ok;
            return self.last;
        }
        let agent = if interp && args_ok {
            let argv: Vec<String> = self.scratch.split(|b| *b == 0).map(|a| String::from_utf8_lossy(a).into_owned()).collect();
            let argv: Vec<&str> = argv.iter().map(String::as_str).collect();
            agent_for_process(&exe_str, &argv, real_path)
        } else {
            agent_for_exe(&exe_str)
        };
        self.pid = pid;
        self.exe.clear();
        self.exe.extend_from_slice(exe);
        std::mem::swap(&mut self.args, &mut self.scratch);
        self.argv_ok = args_ok;
        self.last = agent;
        agent
    }
}

/// Process `pid`'s parent (macOS `proc_pidinfo` PROC_PIDTBSDINFO); 0 when it cannot be read.
#[cfg(target_os = "macos")]
fn parent_pid(pid: u32) -> u32 {
    let mut info: libc::proc_bsdinfo = unsafe { std::mem::zeroed() };
    let size = std::mem::size_of::<libc::proc_bsdinfo>() as libc::c_int;
    let n = unsafe { libc::proc_pidinfo(pid as libc::c_int, libc::PROC_PIDTBSDINFO, 0, (&mut info as *mut libc::proc_bsdinfo).cast(), size) };
    if n == size { info.pbi_ppid } else { 0 }
}

/// Linux: reading the parent costs a `/proc` file read, as much as the command line it would save; only a changed
/// program reads the command line again at once there.
#[cfg(all(unix, not(target_os = "macos")))]
fn parent_pid(_pid: u32) -> u32 {
    0
}

#[cfg(target_os = "macos")]
fn exe_path(pid: u32, buf: &mut [u8; 4096]) -> Option<usize> {
    let n = unsafe { libc::proc_pidpath(pid as i32, buf.as_mut_ptr().cast(), buf.len() as u32) };
    (n > 0).then_some(n as usize)
}

#[cfg(all(unix, not(target_os = "macos")))]
fn exe_path(pid: u32, buf: &mut [u8; 4096]) -> Option<usize> {
    use std::io::Write;
    let mut link = [0u8; 32];
    let mut w = &mut link[..];
    write!(w, "/proc/{pid}/exe\0").ok()?;
    let n = unsafe { libc::readlink(link.as_ptr().cast(), buf.as_mut_ptr().cast(), buf.len()) };
    (n > 0).then_some(n as usize)
}

/// The program process `pid` runs, as [`Probe`] classifies it: its executable's path ([`exe_path`]). A CLI that
/// replaced itself while it runs has no such file any more (agy 1.5.20's self-update moves the running binary to
/// `agy.<digits>.old` and then deletes it). macOS then fails `proc_pidpath` with ENOENT, and only then the path the
/// process was started by is taken, the exec path `KERN_PROCARGS2` keeps ([`exec_path`]); any other failure (a pid
/// that is gone, another user's process) stays no answer. The answer goes through the same allow-list as any other.
#[cfg(target_os = "macos")]
fn program_path(pid: u32, buf: &mut [u8; 4096]) -> Option<usize> {
    // errno cleared first, so the failure read below is this call's own and never an older one
    unsafe { *libc::__error() = 0 };
    if let Some(n) = exe_path(pid, buf) {
        return Some(n);
    }
    // the failed call's own errno, read before anything else can set another
    if std::io::Error::last_os_error().raw_os_error() != Some(libc::ENOENT) {
        return None;
    }
    exec_path(pid, buf)
}

/// Linux still names a replaced executable, with ` (deleted)` added to its path: that mark is taken off.
#[cfg(all(unix, not(target_os = "macos")))]
fn program_path(pid: u32, buf: &mut [u8; 4096]) -> Option<usize> {
    let n = exe_path(pid, buf)?;
    Some(buf[..n].strip_suffix(b" (deleted)").map_or(n, <[u8]>::len))
}

/// `f` over process `pid`'s `KERN_PROCARGS2` (argc, the exec path, padding, argv, environment), or `None` when it
/// cannot be read; the buffer is sized to `KERN_ARGMAX` once and reused.
#[cfg(target_os = "macos")]
fn with_procargs<T>(pid: u32, f: impl FnOnce(&[u8]) -> T) -> Option<T> {
    thread_local! {
        static BUF: std::cell::RefCell<Vec<u8>> = const { std::cell::RefCell::new(Vec::new()) };
    }
    BUF.with(|b| {
        let mut buf = b.borrow_mut();
        if buf.is_empty() {
            let mut max: libc::c_int = 0;
            let mut size = std::mem::size_of::<libc::c_int>();
            let mut mib = [libc::CTL_KERN, libc::KERN_ARGMAX];
            let ok = unsafe { libc::sysctl(mib.as_mut_ptr(), 2, (&mut max as *mut libc::c_int).cast(), &mut size, std::ptr::null_mut(), 0) };
            buf.resize(if ok == 0 && max > 0 { max as usize } else { 1 << 20 }, 0);
        }
        let mut mib = [libc::CTL_KERN, libc::KERN_PROCARGS2, pid as libc::c_int];
        let mut size = buf.len();
        let ok = unsafe { libc::sysctl(mib.as_mut_ptr(), 3, buf.as_mut_ptr().cast(), &mut size, std::ptr::null_mut(), 0) };
        if ok != 0 || size < 4 {
            return None;
        }
        Some(f(&buf[..size]))
    })
}

/// The path process `pid` was started by (the exec path in `KERN_PROCARGS2`, the first field after argc) into `out`;
/// `None` when it cannot be read, is empty or does not fit.
#[cfg(target_os = "macos")]
fn exec_path(pid: u32, out: &mut [u8; 4096]) -> Option<usize> {
    with_procargs(pid, |data| {
        let path = &data[4..];
        let n = path.iter().position(|b| *b == 0).unwrap_or(path.len());
        (n > 0 && n <= out.len()).then(|| {
            out[..n].copy_from_slice(&path[..n]);
            n
        })
    })
    .flatten()
}

/// Process `pid`'s argv into `out`, NUL-separated (no trailing NUL). macOS: from `KERN_PROCARGS2` ([`with_procargs`]).
#[cfg(target_os = "macos")]
fn argv_bytes(pid: u32, out: &mut Vec<u8>) -> bool {
    out.clear();
    with_procargs(pid, |data| {
        let argc = i32::from_ne_bytes([data[0], data[1], data[2], data[3]]).max(0) as usize;
        let mut i = 4;
        while i < data.len() && data[i] != 0 {
            i += 1; // the exec path
        }
        while i < data.len() && data[i] == 0 {
            i += 1; // its padding
        }
        let start = i;
        let mut seen = 0;
        while i < data.len() && seen < argc {
            if data[i] == 0 {
                seen += 1;
            }
            i += 1;
        }
        let end = if seen == argc { i.saturating_sub(1) } else { i };
        out.extend_from_slice(&data[start..end.max(start)]);
    })
    .is_some()
}

/// Linux: `/proc/<pid>/cmdline`.
#[cfg(all(unix, not(target_os = "macos")))]
fn argv_bytes(pid: u32, out: &mut Vec<u8>) -> bool {
    use std::io::Read;
    out.clear();
    let Ok(mut f) = std::fs::File::open(format!("/proc/{pid}/cmdline")) else { return false };
    if f.read_to_end(out).is_err() {
        return false;
    }
    while out.last() == Some(&0) {
        out.pop();
    }
    true
}

/// Windows has no foreground process group: `outermost_agent` over the session program's process tree. An npm CLI
/// runs as `node.exe` (npm's `claude.cmd` shim runs `node …\\@anthropic-ai\\claude-code\\cli.js`): an interpreter's
/// command line is read too, and the script it names is the agent ([`process_agent`]).
#[cfg(windows)]
impl Probe {
    pub fn agent(&mut self, root: u32) -> Option<&'static str> {
        let _ = (&self.exe, &self.args, self.pid);
        (self.last, self.child) = win::look(root);
        self.last
    }

    /// Whether a program other than the session's own runs in front of it, as the last [`Probe::agent`] found it: the
    /// session's program has a child process (Windows has no foreground process group; a shell's command is its child,
    /// and no program replaces a process there as `exec` does, so `shell` is not needed).
    pub fn other(&self, _fg: Option<u32>, _own: Option<u32>, _shell: Option<&ShellProgram>) -> Option<bool> {
        Some(self.child)
    }
}

#[cfg(unix)]
impl Probe {
    /// Whether a program other than the session's own runs in front of it: the terminal's foreground process group
    /// leader `fg` is not the session's program `own` (a shell with job control, as every interactive one is, gives
    /// each command its own group and hands it the terminal). For a shell session (`shell`: the program it started)
    /// also when the leader is the shell's own process but is not at a shell's prompt now: `exec ssh host`, `exec tmux
    /// attach` or `exec psql` keep the shell's pid and its group, and `exec sh -c '…; …'` runs its commands in its own
    /// group ([`is_shell_process`], over what the last [`Probe::agent`] of `fg` read with `argv_always` set: its
    /// executable and its command line, nothing more). A shell with job control turned off (`set +m`) runs commands
    /// in its own group too and is not told from its prompt. `None`: it cannot be told (a shell session whose
    /// foreground, own pid, program or command line could not be read), never "the shell alone".
    pub fn other(&self, fg: Option<u32>, own: Option<u32>, shell: Option<&ShellProgram>) -> Option<bool> {
        let (Some(f), Some(o)) = (fg, own) else { return if shell.is_some() { None } else { Some(false) } };
        if f != o {
            return Some(true);
        }
        let Some(shell) = shell else { return Some(false) };
        if self.pid != f || !self.argv_ok {
            return None;
        }
        let exe = String::from_utf8_lossy(&self.exe);
        let argv: Vec<String> = self.args.split(|b| *b == 0).map(|a| String::from_utf8_lossy(a).into_owned()).collect();
        let argv: Vec<&str> = argv.iter().map(String::as_str).collect();
        Some(!is_shell_process(&exe, &argv, shell, real_path))
    }
}

/// Whether `root` (a session's program) has a child process now, by `all` ((pid, parent) pairs) and `image` (a
/// process's image path and creation time): a command its shell runs. A console host (`conhost.exe`,
/// `OpenConsole.exe`) is no command, and a process created before `root` is no child of it (its own parent ended and
/// the pid went to `root`, as Windows reuses pids). One whose image cannot be read (another user's, an elevated one)
/// counts: it runs all the same.
#[cfg(any(windows, test))]
fn has_child(root: u32, all: &[(u32, u32)], image: impl Fn(u32) -> Option<(String, u64)>) -> bool {
    let born = image(root).map(|(_, t)| t);
    all.iter().any(|&(pid, parent)| {
        parent == root
            && pid != root
            && match image(pid) {
                Some((path, t)) => {
                    let name = stem(file_name(&path)).to_ascii_lowercase();
                    name != "conhost" && name != "openconsole" && born.is_none_or(|b| t >= b)
                }
                None => true,
            }
    })
}

/// The agent process `pid` (image `path`) is on Windows: its image, else, for an interpreter (`node.exe`,
/// `python.exe`), the script its command line (`command_line`, read only then) names.
#[cfg(any(windows, test))]
fn process_agent(pid: u32, path: &str, command_line: impl Fn(u32) -> Option<String>) -> Option<&'static str> {
    if let Some(a) = agent_for_exe(path) {
        return Some(a);
    }
    if !is_interpreter(stem(file_name(path))) {
        return None;
    }
    let argv = split_command_line(&command_line(pid)?);
    let argv: Vec<&str> = argv.iter().map(String::as_str).collect();
    agent_for_process(path, &argv, |_| None)
}

/// A Windows command line split into its arguments: whitespace separates, double quotes group, `\\"` is a quote
/// (enough of the C runtime's rules to find a script path).
#[cfg(any(windows, test))]
fn split_command_line(line: &str) -> Vec<String> {
    let mut args = Vec::new();
    let mut cur = String::new();
    let (mut quoted, mut any) = (false, false);
    let mut chars = line.chars().peekable();
    while let Some(c) = chars.next() {
        match c {
            '\\' if chars.peek() == Some(&'"') => {
                chars.next();
                cur.push('"');
                any = true;
            }
            '"' => {
                quoted = !quoted;
                any = true;
            }
            c if c.is_whitespace() && !quoted => {
                if any {
                    args.push(std::mem::take(&mut cur));
                    any = false;
                }
            }
            c => {
                cur.push(c);
                any = true;
            }
        }
    }
    if any {
        args.push(cur);
    }
    args
}

/// The agent a terminal runs, from its process tree: `root` (the session's program, itself included) and every
/// process under it, by `all` ((pid, parent) pairs) and `image` (a process's image path and creation time). A known
/// CLI owns everything under it, so `omh.exe` that runs `hermes.exe` is omh, as the unix foreground process group
/// leader is: the CLIs under the shell that no other CLI started, and of those the newest; `None` when there is none.
/// A process whose image cannot be read (another user's, an elevated one) is no CLI and is searched through. Windows
/// reuses pids and a parent pid is never updated, so a process created before its parent is no child of it (its own
/// parent ended and the pid went to this one): it and what is under it are left out.
#[cfg(any(windows, test))]
fn outermost_agent(
    root: u32,
    all: &[(u32, u32)],
    image: impl Fn(u32) -> Option<(String, u64)>,
    command_line: impl Fn(u32) -> Option<String>,
) -> Option<&'static str> {
    // (pid, the creation time of its nearest ancestor in the tree whose image was read)
    let mut tree: Vec<(u32, Option<u64>)> = vec![(root, None)];
    let mut found = None;
    let mut i = 0;
    while i < tree.len() {
        let (p, parent_created) = tree[i];
        i += 1;
        let img = image(p);
        let created = img.as_ref().map(|(_, t)| *t);
        if let (Some(t), Some(pt)) = (created, parent_created) {
            if t < pt {
                continue;
            }
        }
        if let Some((created, a)) = img.and_then(|(path, created)| process_agent(p, &path, &command_line).map(|a| (created, a))) {
            // what this CLI runs is its own: not looked at
            if found.is_none_or(|(t, _)| created > t) {
                found = Some((created, a));
            }
            continue;
        }
        let kids: Vec<u32> = all.iter().filter(|(c, parent)| *parent == p && *c != p && !tree.iter().any(|(t, _)| t == c)).map(|(c, _)| *c).collect();
        tree.extend(kids.into_iter().map(|c| (c, created.or(parent_created))));
    }
    found.map(|(_, a)| a)
}

#[cfg(windows)]
mod win {
    use std::ffi::c_void;

    type Handle = *mut c_void;
    const SNAPPROCESS: u32 = 0x2; // TH32CS_SNAPPROCESS
    const QUERY_LIMITED_INFORMATION: u32 = 0x1000; // PROCESS_QUERY_LIMITED_INFORMATION

    #[repr(C)]
    struct ProcessEntry {
        size: u32,
        usage: u32,
        pid: u32,
        heap: usize,
        module: u32,
        threads: u32,
        parent: u32,
        priority: i32,
        flags: u32,
        exe: [u16; 260],
    }

    #[repr(C)]
    #[derive(Default, Clone, Copy)]
    struct FileTime {
        low: u32,
        high: u32,
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateToolhelp32Snapshot(flags: u32, pid: u32) -> Handle;
        fn Process32FirstW(snap: Handle, entry: *mut ProcessEntry) -> i32;
        fn Process32NextW(snap: Handle, entry: *mut ProcessEntry) -> i32;
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> Handle;
        fn QueryFullProcessImageNameW(process: Handle, flags: u32, name: *mut u16, size: *mut u32) -> i32;
        fn GetProcessTimes(process: Handle, created: *mut FileTime, exited: *mut FileTime, kernel: *mut FileTime, user: *mut FileTime) -> i32;
        fn CloseHandle(h: Handle) -> i32;
    }

    #[link(name = "ntdll", kind = "raw-dylib")]
    extern "system" {
        fn NtQueryInformationProcess(process: Handle, class: u32, info: *mut c_void, len: u32, got: *mut u32) -> i32;
    }

    /// (pid, parent) of every process now.
    pub(super) fn processes() -> Vec<(u32, u32)> {
        let mut all = Vec::new();
        unsafe {
            let snap = CreateToolhelp32Snapshot(SNAPPROCESS, 0);
            if snap.is_null() || snap as isize == -1 {
                return all;
            }
            let mut e: ProcessEntry = std::mem::zeroed();
            e.size = std::mem::size_of::<ProcessEntry>() as u32;
            let mut ok = Process32FirstW(snap, &mut e);
            while ok != 0 {
                all.push((e.pid, e.parent));
                ok = Process32NextW(snap, &mut e);
            }
            CloseHandle(snap);
        }
        all
    }

    /// The image path and creation time of `pid`.
    pub(super) fn image(pid: u32) -> Option<(String, u64)> {
        unsafe {
            let h = OpenProcess(QUERY_LIMITED_INFORMATION, 0, pid);
            if h.is_null() {
                return None;
            }
            let mut name = [0u16; 1024];
            let mut len = name.len() as u32;
            let mut t = [FileTime::default(); 4];
            let got = QueryFullProcessImageNameW(h, 0, name.as_mut_ptr(), &mut len) != 0
                && GetProcessTimes(h, &mut t[0], &mut t[1], &mut t[2], &mut t[3]) != 0;
            CloseHandle(h);
            got.then(|| (String::from_utf16_lossy(&name[..len as usize]), ((t[0].high as u64) << 32) | t[0].low as u64))
        }
    }

    /// The command line of `pid` (`ProcessCommandLineInformation`, Windows 8.1 and later), or `None`.
    pub(super) fn command_line(pid: u32) -> Option<String> {
        #[repr(C)]
        struct UnicodeString {
            len: u16,
            max: u16,
            buf: *const u16,
        }
        const COMMAND_LINE_INFORMATION: u32 = 60;
        unsafe {
            let h = OpenProcess(QUERY_LIMITED_INFORMATION, 0, pid);
            if h.is_null() {
                return None;
            }
            // room for the longest command line (32767 UTF-16 units) after its UNICODE_STRING header
            let mut buf = vec![0u64; 8200];
            let mut got = 0u32;
            let status = NtQueryInformationProcess(h, COMMAND_LINE_INFORMATION, buf.as_mut_ptr().cast(), (buf.len() * 8) as u32, &mut got);
            CloseHandle(h);
            if status != 0 {
                return None;
            }
            let us = &*(buf.as_ptr() as *const UnicodeString);
            if us.buf.is_null() {
                return None;
            }
            let _ = us.max;
            Some(String::from_utf16_lossy(std::slice::from_raw_parts(us.buf, us.len as usize / 2)))
        }
    }

    /// The agent under `root` and whether `root` has a child, from one look at the process table.
    pub(super) fn look(root: u32) -> (Option<&'static str>, bool) {
        let all = processes();
        (super::outermost_agent(root, &all, image, command_line), super::has_child(root, &all, image))
    }

    /// The image paths of `root`'s process tree, from one look at the process table (`super::front_tree`).
    pub(super) fn front_programs(root: u32) -> Option<Vec<String>> {
        let all = processes();
        if all.is_empty() {
            return None;
        }
        super::front_tree(root, &all, image)
    }
}

// ---------------------------------------------------------------------------------------------
// The conversation a terminal's Codex holds open (rule 11)
// ---------------------------------------------------------------------------------------------

/// Processes looked at in a terminal's foreground Codex and under it (and in a terminal's whole tree, [`session_tree`]).
const TREE_MAX: usize = 64;

/// The Codex conversation the Codex in the foreground of a terminal holds open. `fg` (the terminal's foreground
/// process) must be Codex by the allow-list match above; it and the Codex processes under it (at most [`TREE_MAX`]
/// processes: npm's `codex.js` runs the native binary as its child) have their open files listed, and a path
/// [`crate::past_chats::rollout_id`] accepts in `home` (the session's Codex home) names the conversation. Codex creates
/// its rollout once the first prompt is answered and keeps it open while it runs, so a process only ever names its
/// own. No file is opened or read, and only the id comes back; when a process holds several (a subagent's thread),
/// the earliest id. Windows lists no open files: `None` there.
#[cfg(unix)]
pub fn codex_conversation(fg: u32, home: &Path) -> Option<String> {
    let is_codex = |pid: u32| Probe::default().agent(pid) == Some("codex");
    if !is_codex(fg) {
        return None;
    }
    let mut tree = vec![fg];
    let mut i = 0;
    while i < tree.len() && tree.len() < TREE_MAX {
        for c in children(tree[i]) {
            if tree.len() < TREE_MAX && !tree.contains(&c) {
                tree.push(c);
            }
        }
        i += 1;
    }
    tree.into_iter()
        .filter(|p| is_codex(*p))
        .flat_map(open_paths)
        .filter_map(|p| crate::past_chats::rollout_id(home, &p))
        .map(|id| id.to_ascii_lowercase())
        .min()
}

#[cfg(windows)]
pub fn codex_conversation(_fg: u32, _home: &Path) -> Option<String> {
    None
}

/// `fg` and the processes under it, nearest first (breadth first, at most [`TREE_MAX`]): where a terminal's Claude
/// Code may be, for matching it to Claude Code's own list of its sessions (agent_state.rs). Windows lists no children
/// here: only `fg` (the session's own program).
#[cfg(unix)]
pub fn tree(fg: u32) -> Vec<u32> {
    let mut tree = vec![fg];
    let mut i = 0;
    while i < tree.len() && tree.len() < TREE_MAX {
        for c in children(tree[i]) {
            if tree.len() < TREE_MAX && !tree.contains(&c) {
                tree.push(c);
            }
        }
        i += 1;
    }
    tree
}

#[cfg(windows)]
pub fn tree(fg: u32) -> Vec<u32> {
    vec![fg]
}

// ---------------------------------------------------------------------------------------------
// Every program in a terminal's foreground, for file links (rule 60)
// ---------------------------------------------------------------------------------------------

/// Most processes [`front_programs`] names: a tree this large or larger is not known whole, and gives no answer.
pub const FRONT_MAX: usize = 64;

/// The executables of `fg` and of every process under it (unix: the terminal's foreground process group leader, as
/// [`tree`] walks it; Windows: the session's own program and its process tree), so file links (file_links.rs) can tell
/// a terminal whose program runs on another computer. Process metadata only: nothing is started or opened. `None` when
/// it cannot be told whole: a process whose executable this user may not read (another user's), or a tree of
/// [`FRONT_MAX`] processes or more. A process that ended while it was looked at, or that has ended and waits for its
/// parent (a zombie, which runs nothing), is left out.
#[cfg(unix)]
pub fn front_programs(fg: u32) -> Option<Vec<String>> {
    let pids = tree(fg);
    if pids.len() >= FRONT_MAX {
        return None;
    }
    let mut out = Vec::with_capacity(pids.len());
    for pid in pids {
        let mut buf = [0u8; 4096];
        let got = exe_path(pid, &mut buf);
        // the failed call's own errno, read before anything else can set another
        let errno = std::io::Error::last_os_error().raw_os_error();
        match got {
            Some(n) => out.push(String::from_utf8_lossy(&buf[..n]).into_owned()),
            None if refused(errno) => return None,
            None => continue,
        }
    }
    (!out.is_empty()).then_some(out)
}

/// Whether a read that failed with `errno` was refused (the process is there and this user may not look at it), as
/// against a process that is gone or a zombie.
#[cfg(unix)]
fn refused(errno: Option<i32>) -> bool {
    matches!(errno, Some(libc::EPERM) | Some(libc::EACCES))
}

#[cfg(windows)]
pub fn front_programs(root: u32) -> Option<Vec<String>> {
    win::front_programs(root)
}

/// The image paths of `root` and every process under it, by `all` ((pid, parent) pairs) and `image` (a process's image
/// path and creation time), breadth first. A process created before `root` is no child of it (Windows reuses pids). A
/// child whose image cannot be read (another user's, an elevated one), or a tree of [`FRONT_MAX`] processes, is `None`:
/// it cannot be told whole.
#[cfg(any(windows, test))]
fn front_tree(root: u32, all: &[(u32, u32)], image: impl Fn(u32) -> Option<(String, u64)>) -> Option<Vec<String>> {
    let (path, born) = image(root)?;
    let mut pids = vec![root];
    let mut out = vec![path];
    let mut i = 0;
    while i < pids.len() {
        let parent = pids[i];
        for &(pid, p) in all {
            if p != parent || pid == parent || pids.contains(&pid) {
                continue;
            }
            let (path, t) = image(pid)?;
            if t < born {
                continue;
            }
            pids.push(pid);
            out.push(path);
            if pids.len() >= FRONT_MAX {
                return None;
            }
        }
        i += 1;
    }
    Some(out)
}

// ---------------------------------------------------------------------------------------------
// A terminal's whole process tree, and a process's name (rule 61: the ports its processes listen on)
// ---------------------------------------------------------------------------------------------

/// Session program `root` and every process under it, nearest first (breadth first, at most [`TREE_MAX`]): the
/// processes started in a terminal, whether in its foreground or not (a dev server sent to the background is one).
/// macOS asks the kernel for each process's children; Linux reads every `/proc/<n>/stat` once; Windows takes one
/// process snapshot and leaves out a process created before its parent (its own parent ended and the pid went to the
/// one in the tree, as Windows reuses pids and never updates a parent pid).
pub fn session_tree(root: u32) -> Vec<u32> {
    walked_tree(root).into_iter().map(|(p, _)| p).collect()
}

/// [`session_tree`] with each process's creation time as this walk read it (Windows; `None` where it could not be
/// read, and on macOS and Linux, which do not need it): a stop ends a Windows process only when the handle it opens
/// has that same time, so a pid that ended and went to another process after the walk is never ended (ports.rs).
#[cfg(target_os = "macos")]
pub fn walked_tree(root: u32) -> Vec<(u32, Option<u64>)> {
    tree(root).into_iter().map(|p| (p, None)).collect()
}

/// The fields after the name in a `/proc/<pid>/stat` line (`pid (name) state ppid …`). The name is raw bytes, cut by
/// the kernel in the middle of a character too, and may hold `)`: only what follows its last `)` is read as text.
#[cfg(any(all(unix, not(target_os = "macos")), test))]
pub(crate) fn proc_stat_fields(stat: &[u8]) -> Option<&str> {
    let close = stat.iter().rposition(|b| *b == b')')?;
    std::str::from_utf8(&stat[close + 1..]).ok()
}

/// The parent pid in a `/proc/<pid>/stat` line.
#[cfg(any(all(unix, not(target_os = "macos")), test))]
fn parse_proc_stat_ppid(stat: &[u8]) -> Option<u32> {
    proc_stat_fields(stat)?.split_whitespace().nth(1)?.parse::<u32>().ok()
}

#[cfg(target_os = "linux")]
pub(crate) fn descendants(roots: &[u32]) -> Vec<u32> {
    use std::collections::{HashMap, HashSet};
    let mut children: HashMap<u32, Vec<u32>> = HashMap::new();
    if let Ok(dir) = std::fs::read_dir("/proc") {
        for entry in dir.flatten() {
            let Some(pid) = entry.file_name().to_str().and_then(|n| n.parse::<u32>().ok()) else { continue };
            let Ok(stat) = std::fs::read(format!("/proc/{pid}/stat")) else { continue };
            let Some(parent) = parse_proc_stat_ppid(&stat) else { continue };
            children.entry(parent).or_default().push(pid);
        }
    }
    let mut pending = roots.to_vec();
    let mut found = HashSet::new();
    while let Some(pid) = pending.pop() {
        if found.insert(pid) {
            if let Some(next) = children.remove(&pid) {
                pending.extend(next);
            }
        }
    }
    found.into_iter().collect()
}

#[cfg(all(unix, not(target_os = "macos")))]
pub fn walked_tree(root: u32) -> Vec<(u32, Option<u64>)> {
    let all: Vec<(u32, u32)> = std::fs::read_dir("/proc")
        .map(|dir| {
            dir.filter_map(|e| e.ok()?.file_name().to_str()?.parse::<u32>().ok())
                .filter_map(|c| {
                    let stat = std::fs::read(format!("/proc/{c}/stat")).ok()?;
                    Some((c, parse_proc_stat_ppid(&stat)?))
                })
                .collect()
        })
        .unwrap_or_default();
    tree_in(root, &all, |_| None)
}

#[cfg(windows)]
pub fn walked_tree(root: u32) -> Vec<(u32, Option<u64>)> {
    tree_in(root, &win::processes(), |p| win::image(p).map(|(_, t)| t))
}

/// [`walked_tree`] from `all` ((pid, parent) pairs) and `born` (a process's creation time, when known, read once per
/// process): `root`, then the processes under it breadth first, at most [`TREE_MAX`], each with its time. A process
/// created before the one it names as its parent is no child of it, and neither is anything under it.
#[cfg(any(not(target_os = "macos"), test))]
pub fn tree_in(root: u32, all: &[(u32, u32)], born: impl Fn(u32) -> Option<u64>) -> Vec<(u32, Option<u64>)> {
    let mut tree = vec![(root, born(root))];
    let mut i = 0;
    while i < tree.len() && tree.len() < TREE_MAX {
        let (p, p_born) = tree[i];
        for &(c, parent) in all {
            if parent != p || c == p || tree.iter().any(|(t, _)| *t == c) || tree.len() >= TREE_MAX {
                continue;
            }
            let c_born = born(c);
            if let (Some(pb), Some(cb)) = (p_born, c_born) {
                if cb < pb {
                    continue;
                }
            }
            tree.push((c, c_born));
        }
        i += 1;
    }
    tree
}

/// The base name of process `pid`'s executable (`node`, `python3.12`, `node.exe`), or `None` when it cannot be read
/// (another user's process, one that ended). Linux's ` (deleted)` mark of a replaced executable is taken off.
#[cfg(unix)]
pub fn exe_name(pid: u32) -> Option<String> {
    let mut buf = [0u8; 4096];
    let n = exe_path(pid, &mut buf)?;
    let path = String::from_utf8_lossy(&buf[..n]).into_owned();
    let path = path.strip_suffix(" (deleted)").unwrap_or(&path);
    Some(file_name(path).to_string()).filter(|s| !s.is_empty())
}

#[cfg(windows)]
pub fn exe_name(pid: u32) -> Option<String> {
    win::image(pid).map(|(path, _)| file_name(&path).to_string()).filter(|s| !s.is_empty())
}

/// Whether a listening socket of process `pid` is an agent CLI's own (rule 61 hides those): `pid` is an agent by the
/// allow-list match ([`agent_for_process`]: its program, or the script its interpreter runs), or it is an interpreter
/// that is not a shell (node, bun, deno, python: an MCP server, a helper) started directly by an agent. A shell the
/// agent started, and whatever runs under that shell (a dev server the agent's Bash tool started), is not.
pub fn held_by_agent(pid: u32, is_agent: &dyn Fn(u32) -> bool, exe_of: &dyn Fn(u32) -> Option<String>, parent_of: &dyn Fn(u32) -> Option<u32>) -> bool {
    if is_agent(pid) {
        return true;
    }
    let helper = exe_of(pid).is_some_and(|e| {
        let n = stem(file_name(&e));
        is_interpreter(n) && !shell_by_name(n)
    });
    helper && parent_of(pid).is_some_and(|p| p > 1 && is_agent(p))
}

/// [`held_by_agent`] over the live process table.
pub fn agent_port(pid: u32) -> bool {
    held_by_agent(pid, &is_agent_process, &exe_name, &parent_of)
}

/// Whether process `pid` is an agent CLI ([`agent_for_process`] over its program and, for an interpreter, its argv).
#[cfg(unix)]
fn is_agent_process(pid: u32) -> bool {
    let mut buf = [0u8; 4096];
    let Some(n) = program_path(pid, &mut buf) else { return false };
    let exe = String::from_utf8_lossy(&buf[..n]).into_owned();
    if agent_for_exe(&exe).is_some() {
        return true;
    }
    if !is_interpreter(stem(file_name(&exe))) {
        return false;
    }
    let mut raw = Vec::new();
    if !argv_bytes(pid, &mut raw) {
        return false;
    }
    let argv: Vec<String> = raw.split(|b| *b == 0).map(|a| String::from_utf8_lossy(a).into_owned()).collect();
    let argv: Vec<&str> = argv.iter().map(String::as_str).collect();
    agent_for_process(&exe, &argv, real_path).is_some()
}

/// Windows reads no command line here (as [`Probe::agent`]): only a native agent CLI is found.
#[cfg(windows)]
fn is_agent_process(pid: u32) -> bool {
    win::image(pid).is_some_and(|(path, _)| agent_for_exe(&path).is_some())
}

/// Process `pid`'s parent, when it can be read.
#[cfg(target_os = "macos")]
fn parent_of(pid: u32) -> Option<u32> {
    Some(parent_pid(pid)).filter(|p| *p > 0)
}

#[cfg(all(unix, not(target_os = "macos")))]
fn parent_of(pid: u32) -> Option<u32> {
    let stat = std::fs::read(format!("/proc/{pid}/stat")).ok()?;
    parse_proc_stat_ppid(&stat).filter(|p| *p > 0)
}

#[cfg(windows)]
fn parent_of(pid: u32) -> Option<u32> {
    win::processes().into_iter().find(|(p, _)| *p == pid).map(|(_, parent)| parent).filter(|p| *p > 0)
}

// ---------------------------------------------------------------------------------------------
// The conversation a Shell terminal's Claude Code runs (rule 11)
// ---------------------------------------------------------------------------------------------

/// Largest `sessions/<pid>.json` read: Claude Code's own record is a few hundred bytes.
const CLAUDE_RECORD_MAX: u64 = 64 * 1024;

/// The Claude Code conversation the Claude Code in the foreground of a terminal runs (a Shell row where the person
/// typed `claude`). `fg` (the terminal's foreground process) must be Claude Code by the allow-list match above, and its
/// own record of its running session, `<home>/sessions/<fg>.json` ([`claude_session_id`]), names it. Only when that
/// process has no record (a wrapper script that runs the CLI as its child) are the Claude Code processes under it looked
/// up, nearest first (breadth first, at most [`TREE_MAX`] processes), and the first one with a record wins; a `claude -p`
/// a hook, the status line or a tool runs under the interactive one never does, as its record is not `interactive`.
/// Only the id comes back. Windows does not do this (its foreground is a search of the session's process tree,
/// `outermost_agent`, and the pid Claude Code records there is not checked against it): `None` there.
#[cfg(unix)]
pub fn claude_conversation(fg: u32, home: &Path) -> Option<String> {
    let is_claude = |pid: u32| Probe::default().agent(pid) == Some("claude");
    if !is_claude(fg) {
        return None;
    }
    if let Some(id) = claude_session_id(home, fg, start_secs(fg)) {
        return Some(id);
    }
    let mut tree = vec![fg];
    let mut i = 0;
    while i < tree.len() && tree.len() < TREE_MAX {
        for c in children(tree[i]) {
            if tree.len() < TREE_MAX && !tree.contains(&c) {
                tree.push(c);
            }
        }
        i += 1;
    }
    tree.into_iter().skip(1).filter(|p| is_claude(*p)).find_map(|p| claude_session_id(home, p, start_secs(p)))
}

#[cfg(windows)]
pub fn claude_conversation(_fg: u32, _home: &Path) -> Option<String> {
    None
}

/// The `sessionId` Claude Code wrote for its running process `pid` in `<home>/sessions/<pid>.json`, lowercased: only
/// when that is a plain file of at most [`CLAUDE_RECORD_MAX`] bytes, opened without following a link
/// ([`open_record`]), holding a JSON object whose `pid` is `pid`, whose `kind` (when it has one) is `interactive`, whose
/// `procStart` (when it has one in the `ps -o lstart` form Claude Code writes, UTC) is within a second of `started` (the
/// live process's start, seconds since the epoch, when known), and whose `sessionId` is a UUID. A record a crashed
/// Claude Code left for a pid now reused, a missing, unreadable or malformed file, another pid, or any other id gives
/// `None`; nothing else of the file is kept.
pub fn claude_session_id(home: &Path, pid: u32, started: Option<i64>) -> Option<String> {
    use std::io::Read;
    let f = open_record(&home.join("sessions").join(format!("{pid}.json")))?;
    let meta = f.metadata().ok()?;
    if !meta.is_file() || meta.len() > CLAUDE_RECORD_MAX {
        return None;
    }
    let mut text = String::new();
    f.take(CLAUDE_RECORD_MAX).read_to_string(&mut text).ok()?;
    let v: serde_json::Value = serde_json::from_str(&text).ok()?;
    if v.get("pid")?.as_u64()? != u64::from(pid) {
        return None;
    }
    if v.get("kind").is_some_and(|k| k.as_str() != Some("interactive")) {
        return None;
    }
    let recorded = v.get("procStart").and_then(|s| s.as_str()).and_then(lstart_secs);
    if let (Some(recorded), Some(started)) = (recorded, started) {
        if (recorded - started).abs() > 1 {
            return None;
        }
    }
    let id = v.get("sessionId")?.as_str()?;
    crate::sessions::is_uuid(id).then(|| id.to_ascii_lowercase())
}

// ---------------------------------------------------------------------------------------------
// The conversation a TERMINALS Antigravity CLI holds open (rule 50, rule 11)
// ---------------------------------------------------------------------------------------------

/// The Antigravity CLI conversation the Antigravity in the foreground of a terminal holds open. `fg` (the terminal's
/// foreground process) must be Antigravity by the allow-list match above; it and the Antigravity processes under it (at
/// most [`TREE_MAX`] processes) have their open files listed, preferring a presence lock [`agy_presence_id`] accepts
/// (`<home>/.gemini/antigravity-cli/presence/<uuid>.lock`, held open for the main conversation even while idle and
/// without subagent databases) and falling back to [`agy_conversation_id`] (`conversations/<uuid>.db`). No file is
/// opened or read, and only the id comes back; when a process holds several of the same kind, the smallest id. Windows
/// lists no open files: `None` there.
#[cfg(unix)]
pub fn agy_conversation(fg: u32, home: &Path) -> Option<String> {
    let is_agy = |pid: u32| Probe::default().agent(pid) == Some("agy");
    if !is_agy(fg) {
        return None;
    }
    let mut tree = vec![fg];
    let mut i = 0;
    while i < tree.len() && tree.len() < TREE_MAX {
        for c in children(tree[i]) {
            if tree.len() < TREE_MAX && !tree.contains(&c) {
                tree.push(c);
            }
        }
        i += 1;
    }
    let paths: Vec<std::path::PathBuf> = tree.into_iter().filter(|p| is_agy(*p)).flat_map(open_paths).collect();
    paths
        .iter()
        .filter_map(|p| agy_presence_id(home, p))
        .min()
        .or_else(|| paths.iter().filter_map(|p| agy_conversation_id(home, p)).min())
}

#[cfg(windows)]
pub fn agy_conversation(_fg: u32, _home: &Path) -> Option<String> {
    None
}

/// The lowercase UUID of Antigravity CLI presence lock file `path`: only `<home>/.gemini/antigravity-cli/presence/
/// <uuid>.lock` itself, a plain file (not a link) directly in that folder once both are resolved
/// ([`crate::past_chats::inside`]); any other folder or name, and another home give `None`. Nothing is opened.
pub fn agy_presence_id(home: &Path, path: &Path) -> Option<String> {
    let root = home.join(".gemini").join("antigravity-cli").join("presence");
    let real = crate::past_chats::inside(&root, path)?;
    let rel = real.strip_prefix(root.canonicalize().ok()?).ok()?;
    let parts: Vec<&str> = rel.iter().map(|c| c.to_str()).collect::<Option<_>>()?;
    let &[name] = parts.as_slice() else { return None };
    let id = name.strip_suffix(".lock")?;
    crate::sessions::is_uuid(id).then(|| id.to_ascii_lowercase())
}

/// The lowercase UUID of Antigravity CLI conversation file `path`: only `<home>/.gemini/antigravity-cli/conversations/
/// <uuid>.db` itself, a plain file (not a link) directly in that folder once both are resolved
/// ([`crate::past_chats::inside`]); its `-wal` and `-shm` companions, any other folder or name, and another home give
/// `None`. Nothing is opened.
pub fn agy_conversation_id(home: &Path, path: &Path) -> Option<String> {
    let root = home.join(".gemini").join("antigravity-cli").join("conversations");
    let real = crate::past_chats::inside(&root, path)?;
    let rel = real.strip_prefix(root.canonicalize().ok()?).ok()?;
    let parts: Vec<&str> = rel.iter().map(|c| c.to_str()).collect::<Option<_>>()?;
    let &[name] = parts.as_slice() else { return None };
    let id = name.strip_suffix(".db")?;
    crate::sessions::is_uuid(id).then(|| id.to_ascii_lowercase())
}

/// Open `path` for reading, never through a link: `O_NOFOLLOW` (and `O_NONBLOCK`, so a FIFO in its place is not
/// waited on) on unix; elsewhere a link is refused by a look first.
fn open_record(path: &Path) -> Option<std::fs::File> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        std::fs::OpenOptions::new().read(true).custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK).open(path).ok()
    }
    #[cfg(not(unix))]
    {
        if std::fs::symlink_metadata(path).ok()?.file_type().is_symlink() {
            return None;
        }
        std::fs::File::open(path).ok()
    }
}

/// `Tue Nov 24 08:40:43 2026` (`ps -o lstart`, read as UTC) as seconds since the epoch; `None` for any other form.
fn lstart_secs(s: &str) -> Option<i64> {
    const MONTHS: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    let w: Vec<&str> = s.split_whitespace().collect();
    let [_, mon, day, time, year] = w.as_slice() else { return None };
    let m = MONTHS.iter().position(|x| x == mon)? as i64 + 1;
    let d: i64 = day.parse().ok().filter(|d| (1..=31).contains(d))?;
    let y: i64 = year.parse().ok().filter(|y| (1970..=9999).contains(y))?;
    let hms: Vec<i64> = time.split(':').map(|p| p.parse().ok()).collect::<Option<_>>()?;
    let [h, mi, se] = hms.as_slice() else { return None };
    if !(0..24).contains(h) || !(0..60).contains(mi) || !(0..61).contains(se) {
        return None;
    }
    // days from 1970-01-01 to y-m-d (proleptic Gregorian)
    let (y2, m2) = if m <= 2 { (y - 1, m + 9) } else { (y, m - 3) };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let doy = (153 * m2 + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + doe - 719_468;
    Some(days * 86_400 + h * 3_600 + mi * 60 + se)
}

/// When process `pid` started, in seconds since the epoch (macOS `proc_pidinfo` PROC_PIDTBSDINFO); `None` when it
/// cannot be read.
#[cfg(target_os = "macos")]
fn start_secs(pid: u32) -> Option<i64> {
    let mut info: libc::proc_bsdinfo = unsafe { std::mem::zeroed() };
    let size = std::mem::size_of::<libc::proc_bsdinfo>() as libc::c_int;
    let n = unsafe { libc::proc_pidinfo(pid as libc::c_int, libc::PROC_PIDTBSDINFO, 0, (&mut info as *mut libc::proc_bsdinfo).cast(), size) };
    (n == size).then_some(info.pbi_start_tvsec as i64)
}

/// Linux: the start tick in `/proc/<pid>/stat` after the boot time in `/proc/stat`.
#[cfg(all(unix, not(target_os = "macos")))]
fn start_secs(pid: u32) -> Option<i64> {
    let stat = std::fs::read(format!("/proc/{pid}/stat")).ok()?;
    let ticks: i64 = proc_stat_fields(&stat)?.split_whitespace().nth(19)?.parse().ok()?;
    let boot: i64 = std::fs::read_to_string("/proc/stat").ok()?.lines().find_map(|l| l.strip_prefix("btime "))?.trim().parse().ok()?;
    let hz = unsafe { libc::sysconf(libc::_SC_CLK_TCK) };
    (hz > 0).then(|| boot + ticks / hz as i64)
}

/// The processes whose parent is `pid`.
#[cfg(target_os = "macos")]
fn children(pid: u32) -> Vec<u32> {
    let mut buf = [0 as libc::pid_t; TREE_MAX];
    let n = unsafe { libc::proc_listchildpids(pid as libc::pid_t, buf.as_mut_ptr().cast(), std::mem::size_of_val(&buf) as libc::c_int) };
    if n <= 0 {
        return Vec::new();
    }
    buf.iter().take(n as usize).filter(|p| **p > 0).map(|p| *p as u32).collect()
}

/// Linux: every `/proc/<n>/stat` whose parent field is `pid`.
#[cfg(all(unix, not(target_os = "macos")))]
fn children(pid: u32) -> Vec<u32> {
    let Ok(dir) = std::fs::read_dir("/proc") else { return Vec::new() };
    let parent = |c: u32| parse_proc_stat_ppid(&std::fs::read(format!("/proc/{c}/stat")).ok()?);
    dir.filter_map(|e| e.ok()?.file_name().to_str()?.parse::<u32>().ok()).filter(|c| parent(*c) == Some(pid)).collect()
}

/// The paths of the regular files process `pid` holds open (macOS: `proc_pidinfo` PROC_PIDLISTFDS, then
/// `proc_pidfdinfo` PROC_PIDFDVNODEPATHINFO for each vnode). Nothing is opened.
#[cfg(target_os = "macos")]
fn open_paths(pid: u32) -> Vec<std::path::PathBuf> {
    use std::os::unix::ffi::OsStrExt;
    /// sys/proc_info.h
    const PROC_PIDFDVNODEPATHINFO: libc::c_int = 2;
    const VREG: libc::c_int = 1;
    #[repr(C)]
    #[allow(dead_code)]
    struct FileInfo {
        openflags: u32,
        status: u32,
        offset: libc::off_t,
        kind: i32,
        guardflags: u32,
    }
    #[repr(C)]
    struct VnodeWithPath {
        pfi: FileInfo,
        pvip: libc::vnode_info_path,
    }
    let pid = pid as libc::c_int;
    let need = unsafe { libc::proc_pidinfo(pid, libc::PROC_PIDLISTFDS, 0, std::ptr::null_mut(), 0) };
    if need <= 0 {
        return Vec::new();
    }
    let each = std::mem::size_of::<libc::proc_fdinfo>();
    let mut fds: Vec<libc::proc_fdinfo> = vec![unsafe { std::mem::zeroed() }; need as usize / each + 16];
    let got = unsafe { libc::proc_pidinfo(pid, libc::PROC_PIDLISTFDS, 0, fds.as_mut_ptr().cast(), (fds.len() * each) as libc::c_int) };
    if got <= 0 {
        return Vec::new();
    }
    fds.truncate(got as usize / each);
    let size = std::mem::size_of::<VnodeWithPath>() as libc::c_int;
    let mut out = Vec::new();
    for fd in fds.iter().filter(|f| f.proc_fdtype == libc::PROX_FDTYPE_VNODE as u32) {
        let mut info: VnodeWithPath = unsafe { std::mem::zeroed() };
        let n = unsafe { libc::proc_pidfdinfo(pid, fd.proc_fd, PROC_PIDFDVNODEPATHINFO, (&mut info as *mut VnodeWithPath).cast(), size) };
        if n != size || info.pvip.vip_vi.vi_type != VREG {
            continue;
        }
        let raw: &[u8; 1024] = unsafe { &*info.pvip.vip_path.as_ptr().cast() };
        let len = raw.iter().position(|b| *b == 0).unwrap_or(raw.len());
        out.push(std::path::PathBuf::from(std::ffi::OsStr::from_bytes(&raw[..len])));
    }
    out
}

/// Linux: where each `/proc/<pid>/fd/*` link points.
#[cfg(all(unix, not(target_os = "macos")))]
fn open_paths(pid: u32) -> Vec<std::path::PathBuf> {
    let Ok(dir) = std::fs::read_dir(format!("/proc/{pid}/fd")) else { return Vec::new() };
    dir.filter_map(|e| std::fs::read_link(e.ok()?.path()).ok()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Rule 61's agent check for a listening process: the agent itself and an interpreter helper (node, python) it
    /// started directly are the agent's; a shell it started, and a dev server under that shell, are not; neither is a
    /// process whose parent is not an agent.
    #[test]
    fn a_port_is_an_agents_own_only_for_the_agent_and_its_direct_helpers() {
        // 1 launchd; 10 a shell; 11 claude; 12 node MCP server under claude; 13 zsh claude's Bash tool started;
        // 14 node dev server under 13; 15 python under the person's shell; 16 codex (native)
        let exe = |p: u32| Some(match p { 10 | 13 => "/bin/zsh", 11 => "/Users/me/.local/share/claude/versions/2.1.3", 12 | 14 => "/usr/local/bin/node", 15 => "/usr/bin/python3", 16 => "/opt/homebrew/bin/codex", _ => "/sbin/launchd" }.to_string());
        let parent = |p: u32| Some(match p { 11 | 15 => 10, 12 | 13 => 11, 14 => 13, 16 => 10, _ => 1 });
        let is_agent = |p: u32| exe(p).and_then(|e| agent_for_exe(&e)).is_some();
        let held = |p: u32| held_by_agent(p, &is_agent, &exe, &parent);
        assert!(held(11), "claude itself");
        assert!(held(16), "codex itself");
        assert!(held(12), "an MCP server node claude started");
        assert!(!held(13), "a shell claude's Bash tool started");
        assert!(!held(14), "a dev server under that shell");
        assert!(!held(15), "a python the person started");
        assert!(!held(10));
        // a parent that cannot be read is no agent
        assert!(!held_by_agent(12, &is_agent, &exe, &|_| None));
    }

    /// The parent in a `/proc/<pid>/stat` line, whatever the process calls itself: Linux cuts a name to 15 bytes, in
    /// the middle of a character too, and a name may hold spaces and `)`.
    #[test]
    fn a_proc_stat_line_gives_its_parent_whatever_the_name_holds() {
        assert_eq!(parse_proc_stat_ppid(b"42 (bash) S 10 42 42 34816 42 4194304 100 0\n"), Some(10));
        assert_eq!(parse_proc_stat_ppid(b"42 (my (odd) prog) 7) R 17 42 42 0 -1\n"), Some(17));
        assert_eq!(parse_proc_stat_ppid(b"42 (bad\xff) S 10 42 42 0 -1\n"), Some(10));
        // five Hangul syllables fill the 15 bytes; one Latin letter before them leaves the last one cut
        assert_eq!(parse_proc_stat_ppid(b"42 (a\xec\x9e\x91\xec\x97\x85\xec\x9e\x90\xeb\x8f\x99\xed\x99) S 10 42\n"), Some(10));
        for cut in [&b""[..], b"42 (bash", b"42 bash S 10 42\n", b"42 (bash)", b"42 (bash) S", b"42 (bash) S \n", b"42 (bash) S x 42\n", b"42 (bash) S -1 42\n", b"42 (bash) S \xff 42\n"] {
            assert_eq!(parse_proc_stat_ppid(cut), None, "{:?}", String::from_utf8_lossy(cut));
        }
    }

    /// A terminal's whole tree (rule 61): its program and everything under it, nearest first, capped, and on Windows
    /// without a process created before the one it names as its parent (a reused pid) or anything under that one.
    #[test]
    fn a_terminals_tree_is_its_program_and_what_runs_under_it() {
        // 10 the shell; 11 npm, 12 node under it; 13 a background job; 20 another terminal's shell, 21 under it
        let pids = |t: Vec<(u32, Option<u64>)>| t.into_iter().map(|(p, _)| p).collect::<Vec<_>>();
        let all = [(10, 1), (11, 10), (12, 11), (13, 10), (20, 1), (21, 20), (1, 0)];
        assert_eq!(pids(tree_in(10, &all, |_| None)), vec![10, 11, 13, 12]);
        assert_eq!(pids(tree_in(20, &all, |_| None)), vec![20, 21]);
        assert_eq!(pids(tree_in(99, &all, |_| None)), vec![99]);
        // 13 was created before 10 (its parent ended and the pid went to the shell): not the shell's, nor what it runs;
        // each process keeps the creation time this walk read (a Windows stop checks its handle against it)
        let born = |p: u32| Some(match p { 13 => 50, 14 => 60, _ => 100 + p as u64 });
        assert_eq!(tree_in(10, &[(11, 10), (13, 10), (14, 13)], born), vec![(10, Some(110)), (11, Some(111))]);
        // at most TREE_MAX processes, however many there are
        let wide: Vec<(u32, u32)> = (2..500).map(|c| (c, 1)).collect();
        assert_eq!(tree_in(1, &wide, |_| None).len(), TREE_MAX);
    }

    #[test]
    fn programs_by_name_and_path() {
        let table: &[(&str, Option<&str>)] = &[
            ("claude", Some("claude")),
            ("/usr/local/bin/claude", Some("claude")),
            ("/Users/me/.local/share/claude/versions/2.1.3", Some("claude")),
            ("/opt/homebrew/Caskroom/claude-code/2.0.1/claude", Some("claude")),
            ("C:\\Users\\me\\.local\\bin\\claude.exe", Some("claude")),
            ("/opt/homebrew/bin/codex", Some("codex")),
            ("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex", Some("codex")),
            ("/usr/lib/node_modules/@openai/codex/vendor/aarch64-apple-darwin/codex/codex", Some("codex")),
            ("opencode", Some("opencode")),
            ("gemini", Some("gemini")),
            ("/Users/me/.grok/bin/grok-1.0.4", Some("grok")),
            ("/Users/me/.grok/downloads/grok", Some("grok")),
            ("/Users/me/.local/bin/omh", Some("omh")),
            ("/Users/me/.hermes/hermes-agent/venv/bin/hermes", Some("hermes")),
            ("/Users/me/.pi/agent/bin/pi", Some("pi")),
            ("/opt/homebrew/Cellar/omp/1.2.0/bin/omp", Some("omp")),
            ("/Users/me/.local/bin/omp", Some("omp")),
            ("/Users/me/.local/bin/omo", Some("omo")),
            ("/Users/me/.local/bin/cursor-agent", Some("cursor")),
            ("aider", Some("aider")),
            ("qwen", Some("qwen")),
            ("COPILOT.EXE", Some("copilot")),
            // Antigravity CLI: one native binary where its installers copy it (macOS/Linux, Windows); its
            // self-update replaces that same file, so the foreground process keeps this path
            ("/Users/me/.local/bin/agy", Some("agy")),
            ("C:\\Users\\me\\AppData\\Local\\agy\\bin\\agy.exe", Some("agy")),
            // a running agy that updated itself keeps the moved-aside binary (`agy.<digits>.old`); nothing looser
            ("/Users/me/.local/bin/agy.1795942766518808000.old", Some("agy")),
            ("/Users/me/.local/bin/agy..old", None),
            ("/Users/me/.local/bin/agy.12a.old", None),
            ("/Users/me/.local/bin/agy.123", None),
            ("/Users/me/.local/bin/xagy.123.old", None),
            ("/Users/me/.local/bin/agy.123.old.bak", None),
            ("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh", Some("dsh")),
        ];
        for (path, want) in table {
            assert_eq!(agent_for_exe(path), *want, "{path}");
        }
    }

    #[test]
    fn node_scripts_by_their_package() {
        let table: &[(&str, Option<&str>)] = &[
            ("/opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js", Some("claude")),
            ("/usr/local/lib/node_modules/@openai/codex/bin/codex.js", Some("codex")),
            ("/Users/me/.bun/install/global/node_modules/@google/gemini-cli/dist/index.js", Some("gemini")),
            ("/usr/lib/node_modules/opencode-ai/bin/opencode", Some("opencode")),
            ("/usr/lib/node_modules/@earendil-works/pi-coding-agent/dist/cli.js", Some("pi")),
            ("/usr/lib/node_modules/@oh-my-pi/pi-coding-agent/dist/cli.js", Some("omp")),
            ("/usr/lib/node_modules/omo-ai/dist/cli.js", Some("omo")),
            ("/usr/lib/node_modules/@xai-official/grok/cli.js", Some("grok")),
            ("/usr/lib/node_modules/@qwen-code/qwen-code/cli.js", Some("qwen")),
            ("C:\\Users\\me\\AppData\\Roaming\\npm\\node_modules\\@anthropic-ai\\claude-code\\cli.js", Some("claude")),
            ("/usr/lib/node_modules/@deepseek-ai/dsh/bin/dsh.js", Some("dsh")),
            ("/srv/app/node_modules/express/index.js", None),
        ];
        for (path, want) in table {
            assert_eq!(agent_for_exe(path), *want, "{path}");
        }
    }

    #[test]
    fn shells_interpreters_unknown_and_shared_names_are_none() {
        for path in [
            "/bin/zsh", "/bin/bash", "/opt/homebrew/bin/fish", "/bin/sh", "/opt/homebrew/bin/nu", "pwsh.exe", "/usr/bin/node",
            "/opt/homebrew/bin/bun", "/usr/bin/python3", "/bin/sleep", "/usr/bin/vim", "", "/",
            // names other programs share, outside an install place of the agent
            "/opt/homebrew/bin/grok", "/usr/local/bin/pi", "/Users/me/.local/bin/dsh", "/usr/lib/node_modules/express/cli.js",
            // a name that only contains an agent's
            "/usr/bin/claude-helper", "/usr/bin/xcodex",
        ] {
            assert_eq!(agent_for_exe(path), None, "{path}");
        }
    }

    #[test]
    fn interpreters_name_the_script_they_run() {
        let none = |_: &str| None;
        assert_eq!(agent_for_process("/usr/bin/node", &["node", "/opt/homebrew/lib/node_modules/@anthropic-ai/claude-code/cli.js"], none), Some("claude"));
        assert_eq!(agent_for_process("/usr/bin/node", &["node", "--no-warnings", "/usr/local/bin/codex"], none), Some("codex"));
        assert_eq!(agent_for_process("/opt/homebrew/bin/bun", &["bun", "/x/node_modules/@google/gemini-cli/dist/index.js"], none), Some("gemini"));
        assert_eq!(agent_for_process("/opt/homebrew/bin/deno", &["deno", "run", "-A", "/x/node_modules/@openai/codex/bin/codex.js"], none), Some("codex"));
        assert_eq!(agent_for_process("/x/venv/bin/python3.12", &["python3", "/Users/me/.local/bin/omh", "chat"], none), Some("omh"));
        assert_eq!(agent_for_process("/usr/bin/python3", &["python3", "-m", "aider"], none), Some("aider"));
        assert_eq!(agent_for_process("/bin/bash", &["sh", "/tmp/t/claude"], none), Some("claude"));
        // an npm bin link: the link's name is shared, its real path is the package's
        let real = |p: &str| (p == "/opt/homebrew/bin/pi").then(|| "/opt/homebrew/lib/node_modules/@earendil-works/pi-coding-agent/dist/cli.js".to_string());
        assert_eq!(agent_for_process("/opt/homebrew/bin/node", &["node", "/opt/homebrew/bin/pi"], real), Some("pi"));
        assert_eq!(agent_for_process("/opt/homebrew/bin/node", &["node", "/opt/homebrew/bin/pi"], none), None);
        // no script: a shell at its prompt, a REPL, `sh -c`'s command text
        assert_eq!(agent_for_process("/bin/zsh", &["-zsh"], none), None);
        assert_eq!(agent_for_process("/bin/zsh", &["/bin/zsh", "-l"], none), None);
        assert_eq!(agent_for_process("/usr/bin/node", &["node"], none), None);
        assert_eq!(agent_for_process("/bin/sh", &["sh", "-c", "sleep 1; claude"], none), None);
        assert_eq!(agent_for_process("/bin/sh", &["sh", "-c", "claude"], none), None);
        assert_eq!(agent_for_process("/usr/bin/node", &["node", "-e", "require('/x/node_modules/@openai/codex')"], none), None);
        assert_eq!(agent_for_process("/usr/bin/node", &["node", "/srv/app/server.js"], none), None);
        // a program that is no interpreter: its arguments do not count
        assert_eq!(agent_for_process("/usr/bin/vim", &["vim", "/tmp/claude"], none), None);
        assert_eq!(agent_for_process("/usr/local/bin/claude", &["claude", "--resume"], none), Some("claude"));
    }

    #[test]
    fn every_agent_omher_starts_is_found_by_its_program() {
        for a in AGENTS.iter().filter(|a| !SHARED_NAMES.contains(&a.program)) {
            assert_eq!(agent_for_exe(a.program), Some(a.id), "{}", a.id);
        }
        for e in &ACP_LIST {
            assert_eq!(agent_for_exe(e.agent.program), Some(e.agent.id), "{}", e.agent.id);
        }
    }

    /// Whether the Windows probe finds a command under `root` in a fake process tree: (pid, parent, image, time).
    fn child(root: u32, procs: &[(u32, u32, &str, u64)]) -> bool {
        let all: Vec<(u32, u32)> = procs.iter().map(|(p, parent, _, _)| (*p, *parent)).collect();
        has_child(root, &all, |pid| procs.iter().find(|(p, ..)| *p == pid).filter(|(_, _, exe, _)| !exe.is_empty()).map(|(_, _, exe, t)| (exe.to_string(), *t)))
    }

    #[test]
    fn a_command_under_the_shell_is_another_program_in_front() {
        const CARGO: &str = "C:\\Users\\me\\.cargo\\bin\\cargo.exe";
        const CONHOST: &str = "C:\\Windows\\System32\\conhost.exe";
        // the shell at its prompt: nothing under it, or only its console host
        assert!(!child(10, &[(10, 1, CMD, 100)]));
        assert!(!child(10, &[(10, 1, CMD, 100), (11, 10, CONHOST, 101)]));
        // a build it runs
        assert!(child(10, &[(10, 1, CMD, 100), (12, 10, CARGO, 105)]));
        // a process older than the shell whose parent pid is the shell's reused one is not its child
        assert!(!child(10, &[(10, 1, CMD, 100), (13, 10, CARGO, 50)]));
        // one whose image cannot be read runs all the same
        assert!(child(10, &[(10, 1, CMD, 100), (14, 10, "", 0)]));
        // a grandchild alone is not looked for: its parent is the child
        assert!(!child(10, &[(10, 1, CMD, 100), (15, 99, CARGO, 105)]));
    }

    #[cfg(unix)]
    #[test]
    fn unix_another_program_is_a_foreground_leader_that_is_not_the_session_program() {
        let p = Probe::default();
        assert_eq!(p.other(Some(40), Some(40), None), Some(false));
        assert_eq!(p.other(Some(41), Some(40), None), Some(true));
        assert_eq!(p.other(None, Some(40), None), Some(false));
        assert_eq!(p.other(Some(41), None, None), Some(false));
        // a shell session: another group leader is another program; its own process not read (or unreadable), or no
        // foreground at all, cannot be told, never "the shell alone"
        let zsh = sp("/bin/zsh", "zsh");
        let zsh = Some(&zsh);
        assert_eq!(p.other(Some(41), Some(40), zsh), Some(true));
        assert_eq!(p.other(Some(40), Some(40), zsh), None);
        assert_eq!(p.other(None, Some(40), zsh), None);
        assert_eq!(p.other(Some(40), None, zsh), None);
    }

    /// The shell a session started, as [`ShellProgram`] records it.
    fn sp(path: &str, name: &str) -> ShellProgram {
        ShellProgram { path: path.into(), name: name.into() }
    }

    /// The shell itself in front, told by what its process runs (confirm review N1): the program omher started, or a
    /// shell by name, plain or as a login shell (`-zsh`); `exec zsh` and `exec bash` are still a shell; `exec ssh`,
    /// `exec tmux`, `exec psql`, `exec python` and a script a shell runs are not.
    #[test]
    fn a_shell_is_known_by_its_program_or_a_shell_name_and_nothing_else_is() {
        let zsh = &sp("/bin/zsh", "zsh");
        let none = |_: &str| None;
        assert!(is_shell_process("/bin/zsh", &["/bin/zsh", "-l"], zsh, none));
        assert!(is_shell_process("/bin/zsh", &["-zsh"], zsh, none));
        assert!(is_shell_process("/opt/homebrew/Cellar/zsh/5.9/bin/zsh", &["zsh"], &sp("/bin/bash", "bash"), none));
        assert!(is_shell_process("/usr/bin/bash", &["bash", "--login", "-i"], zsh, none));
        for name in SHELL_NAMES {
            assert!(shell_by_name(name), "{name}");
            assert!(shell_by_name(&format!("-{name}")), "{name}");
        }
        assert!(shell_by_name("BASH") && !shell_by_name("pwsh.exe") && !shell_by_name("-pwsh"));
        assert!(!shell_by_name("shasum") && !shell_by_name("bashful") && !shell_by_name("-") && !shell_by_name(""));
        // Linux: a shell whose file an update replaced
        assert!(is_shell_process("/usr/bin/zsh (deleted)", &["-zsh"], &sp("/usr/bin/zsh", "zsh"), none));
        // the program omher started, by its real path, whatever its name (a shell under a name of the person's)
        let mine = &sp("/opt/tools/myshell", "myshell");
        assert!(is_shell_process("/opt/tools/myshell", &["/opt/tools/myshell", "-l"], mine, none));
        assert!(is_shell_process("/opt/tools/myshell", &["-myshell"], mine, none));
        // an interpreted shell is its script: xonsh under python, by name or by the script's real path
        assert!(is_shell_process("/usr/bin/python3.12", &["python3", "/home/u/.local/bin/xonsh", "--login"], &sp("/opt/x", "x"), none));
        assert!(is_shell_process("/usr/bin/python3.12", &["python3", "/usr/local/bin/xsh"], &sp("/opt/xonsh/xsh", "python3"), |s| (s == "/usr/local/bin/xsh").then(|| "/opt/xonsh/xsh".to_string())));
        // what `exec` can put in the shell's place that is no shell
        for (exe, argv) in [
            ("/usr/bin/ssh", vec!["ssh", "host"]),
            ("/opt/homebrew/bin/tmux", vec!["tmux", "attach"]),
            ("/usr/bin/psql", vec!["psql"]),
            ("/usr/bin/python3", vec!["python3"]),
            ("/usr/local/bin/claude", vec!["claude"]),
        ] {
            assert!(!is_shell_process(exe, &argv, zsh, none), "{exe}");
        }
        // a shell running a script runs that script, not its prompt
        assert!(!is_shell_process("/bin/bash", &["bash", "./repl.sh"], &sp("/bin/bash", "bash"), none));
    }

    /// A shell told to run a command is not at its prompt, and a multi-call program found by the recorded path runs
    /// whichever program its argv[0] names (second pass A1).
    #[test]
    fn a_shell_running_a_command_or_busybox_running_another_program_is_not_the_shell() {
        let none = |_: &str| None;
        let zsh = &sp("/bin/zsh", "zsh");
        for argv in [vec!["sh", "-c", "ssh host; echo bye"], vec!["bash", "-lc", "psql; :"], vec!["zsh", "-ic", "x; y"], vec!["fish", "--command", "ssh h"], vec!["pwsh", "-Command", "ssh h"], vec!["pwsh", "-File", "x.ps1"]] {
            let exe = format!("/bin/{}", argv[0]);
            assert!(!is_shell_process(&exe, &argv, zsh, none), "{argv:?}");
        }
        // what a login or interactive shell is started with is no command
        for flag in ["-l", "-i", "--login", "-li", "-o", "-NoLogo", "-f"] {
            assert!(!runs_a_command(flag), "{flag}");
        }
        // busybox, the program the session started (as `sh`), runs whichever program argv[0] names
        let busybox = &sp("/bin/busybox", "sh");
        assert!(!is_shell_process("/bin/busybox", &["vi", "notes.txt"], busybox, none));
        assert!(!is_shell_process("/bin/busybox", &[], busybox, none), "no argv[0]: not told to be the shell");
        assert!(is_shell_process("/bin/busybox", &["-sh"], busybox, none));
        assert!(is_shell_process("/bin/busybox", &["/bin/sh", "-l"], busybox, none));
        // elvish has no job control: never a shell by name (a session that started it still has it by its path)
        assert!(!SHELL_NAMES.contains(&"elvish"));
        assert!(is_shell_process("/opt/elvish", &["/opt/elvish"], &sp("/opt/elvish", "elvish"), none));
        assert!(!is_shell_process("/opt/elvish", &["elvish"], zsh, none));
    }

    /// Every form a shell is told to run a command in, and a script given to any shell, is not its prompt; what a login
    /// or interactive shell is started with still is (final check of A1).
    #[test]
    fn every_command_form_and_a_script_for_any_shell_is_not_the_prompt() {
        let none = |_: &str| None;
        let zsh = &sp("/bin/zsh", "zsh");
        for argv in [
            vec!["fish", "--command=ssh host; echo"],
            vec!["fish", "--command", "ssh host"],
            vec!["nu", "--commands", "ls"],
            vec!["bash", "-Cc", "ssh host; echo"],
            vec!["zsh", "-Fc", "ssh host; echo"],
            vec!["bash", "-xvliemc", "ssh host; echo"],
        ] {
            assert!(!is_shell_process(&format!("/bin/{}", argv[0]), &argv, zsh, none), "{argv:?}");
        }
        for flag in ["-l", "-i", "--login", "-li", "-C", "-NoLogo", "-f", "-NoProfile", "-Interactive", "--commandline-off"] {
            let command = flag.starts_with("--command");
            assert_eq!(runs_a_command(flag), command, "{flag}");
            if !command {
                assert!(is_shell_process("/bin/zsh", &["zsh", flag], zsh, none), "{flag}");
            }
        }
        // a script given to a shell that is no interpreter here, by name or by the recorded path
        for (exe, argv) in [("/bin/fish", vec!["fish", "x.fish"]), ("/bin/tcsh", vec!["tcsh", "x.csh"]), ("/usr/bin/nu", vec!["nu", "x.nu"]), ("/opt/xonsh", vec!["xonsh", "x.xsh"])] {
            assert!(!is_shell_process(exe, &argv, zsh, none), "{argv:?}");
        }
        let mine = &sp("/opt/tools/myshell", "myshell");
        assert!(!is_shell_process("/opt/tools/myshell", &["myshell", "job.sh"], mine, none));
        assert!(!is_shell_process("/usr/bin/python3", &["python3", "/home/u/.local/bin/xonsh", "x.xsh"], zsh, none));
        assert!(is_shell_process("/usr/bin/python3", &["python3", "/home/u/.local/bin/xonsh", "--login"], zsh, none));
        // an option's value reads as a script: it fails closed, which omher's own `[$SHELL, -l]` never meets
        assert!(!is_shell_process("/bin/zsh", &["zsh", "-o", "vi"], zsh, none));
        assert!(is_shell_process("/bin/tcsh", &["-tcsh"], zsh, none));
    }

    /// The probe tells this process (a test binary) from a shell, and a process it could not read cannot be told.
    #[cfg(unix)]
    #[test]
    fn the_probe_tells_the_shell_from_what_runs_in_its_process() {
        let me = std::process::id();
        let exe = std::fs::canonicalize(std::env::current_exe().unwrap()).unwrap();
        let mine = ShellProgram { path: exe.clone(), name: file_name(&std::env::args().next().unwrap()).to_string() };
        // without its command line it cannot be told
        let mut p = Probe::default();
        let _ = p.agent(me);
        assert_eq!(p.other(Some(me), Some(me), Some(&mine)), None);
        let mut p = Probe { argv_always: true, ..Probe::default() };
        let _ = p.agent(me);
        assert_eq!(p.other(Some(me), Some(me), Some(&sp("/bin/zsh", "zsh"))), Some(true));
        // the recorded program, at its "prompt" only while the runner gave it no argument that is no option (a test
        // filter reads as a script): the probe read its real command line
        let at_prompt = std::env::args().skip(1).all(|a| a.starts_with('-'));
        assert_eq!(p.other(Some(me), Some(me), Some(&mine)), Some(!at_prompt));
        // a pid nobody has: its program cannot be read
        let mut q = Probe { argv_always: true, ..Probe::default() };
        let _ = q.agent(0x7fff_fff0);
        assert_eq!(q.other(Some(0x7fff_fff0), Some(0x7fff_fff0), Some(&mine)), None);
    }

    /// The Windows probe's choice over a fake process tree: (pid, parent, image, creation time).
    fn pick(root: u32, procs: &[(u32, u32, &str, u64)]) -> Option<&'static str> {
        pick_with(root, procs, &[])
    }

    /// [`pick`] with the command lines `lines` ((pid, command line)) the probe may read.
    fn pick_with(root: u32, procs: &[(u32, u32, &str, u64)], lines: &[(u32, &str)]) -> Option<&'static str> {
        let all: Vec<(u32, u32)> = procs.iter().map(|(p, parent, _, _)| (*p, *parent)).collect();
        outermost_agent(
            root,
            &all,
            |pid| procs.iter().find(|(p, ..)| *p == pid).filter(|(_, _, exe, _)| !exe.is_empty()).map(|(_, _, exe, t)| (exe.to_string(), *t)),
            |pid| lines.iter().find(|(p, _)| *p == pid).map(|(_, l)| l.to_string()),
        )
    }

    /// The Windows report: Claude Code installed with npm runs as `node.exe` under its `claude.cmd` shim, so the
    /// image alone named no agent and Shift+Enter sent the prompt. The node's command line names the package script.
    #[test]
    fn windows_an_npm_cli_under_node_is_found_by_its_script() {
        let cli = "C:\\Users\\me\\AppData\\Roaming\\npm\\node_modules\\@anthropic-ai\\claude-code\\cli.js";
        let tree = [(2, 1, CMD, 2), (3, 2, CMD, 3), (4, 3, NODE, 4)];
        let line = format!("\"{NODE}\"  \"{cli}\" --resume");
        assert_eq!(pick_with(2, &tree, &[(4, &line)]), Some("claude"));
        // no command line read (a pid that ended, access refused): none, as before
        assert_eq!(pick_with(2, &tree, &[]), None);
        // node running something else is no agent, and command text is no script
        assert_eq!(pick_with(2, &tree, &[(4, "node C:\\work\\server.js")]), None);
        assert_eq!(pick_with(2, &tree, &[(4, "node -e x")]), None);
        // a non-interpreter's command line is never taken
        assert_eq!(pick_with(2, &[(2, 1, CMD, 2)], &[(2, &line)]), None);
    }

    #[test]
    fn windows_command_lines_split_like_the_c_runtime() {
        let got = split_command_line("\"C:\\Program Files\\nodejs\\node.exe\"  a.js \"b c\" d\\\"e");
        assert_eq!(got, ["C:\\Program Files\\nodejs\\node.exe", "a.js", "b c", "d\"e"]);
        assert_eq!(split_command_line("  "), Vec::<String>::new());
        assert_eq!(split_command_line("x \"\""), ["x", ""]);
    }

    const CMD: &str = "C:\\Windows\\System32\\cmd.exe";
    const PY: &str = "C:\\Users\\me\\AppData\\Local\\omh\\venv\\Scripts\\python.exe";
    const OMH: &str = "C:\\Users\\me\\AppData\\Local\\omh\\venv\\Scripts\\omh.exe";
    const HERMES: &str = "C:\\Users\\me\\AppData\\Local\\hermes\\hermes-agent\\venv\\Scripts\\hermes.exe";
    const NODE: &str = "C:\\Program Files\\nodejs\\node.exe";

    /// #3130: the tree under a Windows terminal running `omh` (a Toolhelp32 snapshot): omh.exe starts hermes.exe,
    /// which is newer, yet the terminal runs omh, as the unix foreground process group leader says.
    #[test]
    fn windows_a_cli_owns_the_cli_it_runs() {
        let tree = [
            (1, 0, "C:\\Users\\me\\AppData\\Local\\omher\\omher.exe", 1),
            (2, 1, CMD, 2),
            (3, 2, OMH, 3),
            (4, 3, PY, 4),
            (5, 4, PY, 5),
            (6, 5, HERMES, 6),
            (7, 6, PY, 7),
            (8, 7, NODE, 8),
            (9, 8, PY, 9),
            (10, 9, PY, 10),
            (11, 10, PY, 11),
            // another terminal's newer Hermes is not under this one
            (12, 1, HERMES, 12),
        ];
        assert_eq!(agent_for_exe(OMH), Some("omh"));
        assert_eq!(agent_for_exe(HERMES), Some("hermes"));
        assert_eq!(pick(2, &tree), Some("omh"));
        // the session's program is omh itself
        assert_eq!(pick(3, &tree), Some("omh"));
        // what omh runs is not looked at: images read are cmd's and omh's only
        let reads = std::cell::Cell::new(0);
        let all: Vec<(u32, u32)> = tree.iter().map(|(p, parent, _, _)| (*p, *parent)).collect();
        let got = outermost_agent(
            2,
            &all,
            |pid| {
                reads.set(reads.get() + 1);
                tree.iter().find(|(p, ..)| *p == pid).map(|(_, _, exe, t)| (exe.to_string(), *t))
            },
            |_| None,
        );
        assert_eq!((got, reads.get()), (Some("omh"), 2));
    }

    #[test]
    fn windows_hermes_on_its_own_is_hermes() {
        let tree = [(2, 1, CMD, 2), (6, 2, HERMES, 6), (7, 6, PY, 7), (8, 7, NODE, 8), (9, 8, PY, 9)];
        assert_eq!(pick(2, &tree), Some("hermes"));
        assert_eq!(pick(6, &tree), Some("hermes"));
    }

    #[test]
    fn windows_the_outermost_cli_below_programs_that_are_none() {
        let codex = "C:\\Users\\me\\AppData\\Roaming\\npm\\node_modules\\@openai\\codex\\vendor\\x86_64-pc-windows-msvc\\codex\\codex.exe";
        let claude = "C:\\Users\\me\\.local\\bin\\claude.exe";
        // npm's codex.cmd: cmd > node (no CLI by its image here) > codex.exe
        assert_eq!(pick(2, &[(2, 1, CMD, 2), (3, 2, NODE, 3), (4, 3, codex, 4)]), Some("codex"));
        // a process whose image cannot be read (another user's, elevated) is searched through
        assert_eq!(pick(2, &[(2, 1, CMD, 2), (3, 2, "", 3), (4, 3, claude, 4)]), Some("claude"));
        // two CLIs the shell started side by side: the newer; a CLI one of them runs does not count
        let side = [(2, 1, CMD, 2), (3, 2, claude, 3), (4, 2, codex, 5), (5, 4, HERMES, 9)];
        assert_eq!(pick(2, &side), Some("codex"));
        // a shell at its prompt, a pid with no process
        assert_eq!(pick(2, &[(2, 1, CMD, 2), (3, 2, NODE, 3)]), None);
        assert_eq!(pick(99, &[(2, 1, CMD, 2)]), None);
    }

    /// Windows reuses pids: a process older than the one now holding its parent's pid is no child of it.
    #[test]
    fn windows_a_reused_parent_pid_adopts_nothing() {
        let claude = "C:\\Users\\me\\.local\\bin\\claude.exe";
        // omher's launcher ended and this terminal's cmd.exe got its pid: omher.exe and every other session (older
        // than cmd) are not under it
        assert_eq!(pick(2, &[(2, 1, CMD, 5), (3, 2, claude, 1)]), None);
        let reused = [(2, 1, CMD, 5), (3, 2, "C:\\Users\\me\\AppData\\Local\\omher\\omher.exe", 1), (4, 3, claude, 2), (6, 2, NODE, 6), (7, 6, HERMES, 7)];
        assert_eq!(pick(2, &reused), Some("hermes"));
        // across an unreadable image the nearest readable ancestor's time stands
        assert_eq!(pick(2, &[(2, 1, CMD, 5), (3, 2, "", 6), (4, 3, claude, 1)]), None);
        // started in the same tick as its parent: still its child
        assert_eq!(pick(2, &[(2, 1, CMD, 5), (3, 2, claude, 5)]), Some("claude"));
    }

    #[test]
    fn windows_parent_cycles_and_self_parents_end() {
        let claude = "C:\\Users\\me\\.local\\bin\\claude.exe";
        assert_eq!(pick(2, &[(2, 3, CMD, 2), (3, 2, NODE, 3)]), None);
        assert_eq!(pick(2, &[(2, 2, CMD, 2)]), None);
        assert_eq!(pick(2, &[(2, 4, CMD, 2), (3, 2, NODE, 3), (4, 3, claude, 4)]), Some("claude"));
    }

    #[cfg(unix)]
    #[test]
    fn the_probe_reads_this_process() {
        let mut p = Probe::default();
        // the test binary is no agent, and asking again answers from what was kept
        assert_eq!(p.agent(std::process::id()), None);
        assert_eq!(p.agent(std::process::id()), None);
        assert!(!p.exe.is_empty());
        // a pid nobody has
        assert_eq!(p.agent(0x7fff_fff0), None);
    }

    #[cfg(unix)]
    #[test]
    fn an_interpreters_argv_is_read_while_new_then_every_five_seconds() {
        use std::time::{Duration, Instant};
        let t0 = Instant::now();
        let at = |s: u64| t0 + Duration::from_millis(s);
        let mut c = ArgvClock::default();
        assert!(c.due(7, 1, false, at(0)), "first seen");
        assert!(c.due(7, 1, true, at(1000)), "within 2 s");
        assert!(c.due(7, 1, true, at(1999)));
        assert!(!c.due(7, 1, true, at(2000)), "past 2 s, 1 s after the last read");
        assert!(!c.due(7, 1, true, at(6998)));
        assert!(c.due(7, 1, true, at(6999)), "5 s after the last read");
        assert!(!c.due(7, 1, true, at(8000)));
        // an exec (other program), a reused pid (other parent) and another process: read at once, new again
        assert!(c.due(7, 1, false, at(8100)));
        assert!(c.due(7, 1, true, at(9000)));
        assert!(!c.due(7, 1, true, at(10200)));
        assert!(c.due(7, 2, true, at(10300)));
        assert!(c.due(8, 2, true, at(10400)));
        assert!(c.due(8, 2, true, at(12300)));
        assert!(!c.due(8, 2, true, at(12500)));
        // a parent that could not be read this time (0) is no new parent: the clock keeps its pace
        assert!(!c.due(8, 0, true, at(12600)));
        assert!(!c.due(8, 2, true, at(12700)));
        assert!(c.due(8, 0, true, at(17300)), "5 s after the last read");
        // first seen with the parent unread: the first parent read is adopted, not taken for a new one
        assert!(c.due(9, 0, false, at(20000)));
        assert!(!c.due(9, 3, true, at(23000)));
        assert!(c.due(9, 4, true, at(23100)), "then another parent is a reused pid");
    }

    /// 60 probes of one interpreter process a second apart (the poller's cadence while a terminal is busy): the argv
    /// is read 13 times, not 60, and every answer is the one an uncached probe gives.
    #[cfg(unix)]
    #[test]
    fn sixty_probes_of_an_interpreter_read_its_argv_thirteen_times() {
        use std::time::{Duration, Instant};
        let tmp = std::env::temp_dir().join(format!("omher-fg-argv-{}", std::process::id()));
        std::fs::create_dir_all(&tmp).unwrap();
        let script = tmp.join("claude");
        std::fs::write(&script, "sleep 30\n").unwrap();
        let mut child = std::process::Command::new("/bin/sh").arg(&script).stdin(std::process::Stdio::null()).spawn().unwrap();
        let pid = child.id();
        assert_eq!(wait_for(|| Probe::default().agent(pid).map(String::from)).as_deref(), Some("claude"));
        // macOS's /bin/sh is a stub that execs the selected shell (/bin/bash) a moment after it starts: a program
        // change the cache rightly reads the argv again for. Start counting once the program has stopped changing,
        // or a loaded runner's late exec lands inside the 60 probes as a 14th read
        let exe_now = || {
            let mut b = [0u8; 4096];
            exe_path(pid, &mut b).map(|n| b[..n].to_vec())
        };
        let mut stable = 0;
        let mut last = exe_now();
        for _ in 0..100 {
            std::thread::sleep(Duration::from_millis(20));
            let now = exe_now();
            stable = if now.is_some() && now == last { stable + 1 } else { 0 };
            last = now;
            if stable >= 10 {
                break;
            }
        }
        assert!(stable >= 10, "the program kept changing: {last:?}");
        let t0 = Instant::now();
        // the cache is what is under test, not the OS: read the real argv once (retrying, as a loaded macOS runner's
        // KERN_PROCARGS2 can fail for a moment) and hand those bytes to every read the cache asks for
        let mut real = Vec::new();
        assert!(wait_for(|| argv_bytes(pid, &mut real).then(String::new)).is_some(), "the real argv could not be read");
        let mut reads = 0;
        let mut counted = |_: u32, out: &mut Vec<u8>| {
            reads += 1;
            out.clear();
            out.extend_from_slice(&real);
            true
        };
        let mut p = Probe::default();
        for i in 0..60 {
            let got = p.agent_at(pid, t0 + Duration::from_secs(i), &mut counted);
            // the uncached reference reads the argv afresh, and on a loaded macOS runner that read can fail for a
            // moment (KERN_PROCARGS2), answering None once; retry it so the comparison is about the cache
            let fresh = wait_for(|| Probe::default().agent(pid).map(String::from));
            assert_eq!(got, fresh.as_deref(), "probe {i}");
            assert_eq!(got, Some("claude"));
        }
        let _ = child.kill();
        let _ = child.wait();
        let _ = std::fs::remove_dir_all(&tmp);
        assert_eq!(reads, 13, "argv reads over 60 probes (before this cache: 60)");
    }

    /// A Codex stand-in: `sh <dir>/codex <file>` is Codex by its script's name, and holds `<file>` open (fd 3) while
    /// it waits on a `sleep`. `body` replaces that when given.
    #[cfg(unix)]
    fn fake_codex(dir: &Path, file: &Path, body: Option<String>) -> std::process::Child {
        let script = dir.join("codex");
        std::fs::create_dir_all(dir).unwrap();
        std::fs::write(&script, body.unwrap_or_else(|| "exec 3<\"$1\"\nsleep 30\nexit 0\n".into())).unwrap();
        std::process::Command::new("/bin/sh").arg(&script).arg(file).stdin(std::process::Stdio::null()).spawn().unwrap()
    }

    #[cfg(unix)]
    /// Waits for what must come, for at most 30 s: macOS checks a new program (a stand-in) the first time it runs, which
    /// takes seconds while many wait for it.
    fn wait_for(mut f: impl FnMut() -> Option<String>) -> Option<String> {
        for _ in 0..600 {
            if let Some(v) = f() {
                return Some(v);
            }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        None
    }

    #[cfg(unix)]
    #[test]
    fn a_running_codex_names_the_rollout_it_holds_open_and_nothing_else() {
        let tmp = std::env::temp_dir().join(format!("omher-fg-codex-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let home = tmp.join("codex-home");
        let id = "01a1f468-1e1a-7ef3-903a-6d156e670edf";
        let rollout = home.join(format!("sessions/2026/01/01/rollout-x-{id}.jsonl"));
        std::fs::create_dir_all(rollout.parent().unwrap()).unwrap();
        std::fs::write(&rollout, "{}\n").unwrap();
        let mut codex = fake_codex(&tmp.join("bin"), &rollout, None);
        let pid = codex.id();
        // right after spawn the child can still be the forked test binary (Linux: before its exec of /bin/sh)
        assert_eq!(wait_for(|| Probe::default().agent(pid).map(String::from)).as_deref(), Some("codex"));
        assert_eq!(wait_for(|| codex_conversation(pid, &home)).as_deref(), Some(id));
        // only the open files of that process count, and only in its own Codex home
        assert!(open_paths(pid).iter().any(|p| p.ends_with(format!("rollout-x-{id}.jsonl"))));
        assert_eq!(codex_conversation(pid, &tmp.join("other-home")), None);
        // a program that is not Codex holds nothing for it, even with a rollout open: this test, after opening one
        let held = std::fs::File::open(&rollout).unwrap();
        assert_eq!(codex_conversation(std::process::id(), &home), None);
        drop(held);
        // Codex started by something that is Codex too (npm's codex.js runs the binary as its child)
        let inner = tmp.join("inner");
        std::fs::create_dir_all(&inner).unwrap();
        std::fs::write(inner.join("codex"), "exec 3<\"$1\"\nsleep 30\nexit 0\n").unwrap();
        let mut parent = fake_codex(&tmp.join("outer"), &rollout, Some(format!("/bin/sh {} \"$1\"\nexit 0\n", inner.join("codex").display())));
        assert!(!open_paths(parent.id()).iter().any(|p| p.ends_with(format!("rollout-x-{id}.jsonl"))));
        assert_eq!(wait_for(|| codex_conversation(parent.id(), &home)).as_deref(), Some(id));
        // a process that ended holds nothing
        let _ = codex.kill();
        let _ = codex.wait();
        assert_eq!(codex_conversation(pid, &home), None);
        for c in children(parent.id()) {
            unsafe { libc::kill(c as libc::pid_t, libc::SIGKILL) };
        }
        let _ = parent.kill();
        let _ = parent.wait();
        let _ = std::fs::remove_dir_all(&tmp);
    }

    /// Claude Code's record of a running session gives its id only when the file is that process's own and the id is a
    /// UUID; anything else gives nothing.
    #[test]
    fn a_claude_record_names_its_session_only_for_its_own_pid_and_a_uuid() {
        let home = std::env::temp_dir().join(format!("omher-fg-claude-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        let dir = home.join("sessions");
        std::fs::create_dir_all(&dir).unwrap();
        let id = "5d0f3c2a-9b1e-4c7d-8a6f-0e1d2c3b4a59";
        let put = |pid: u32, body: &str| std::fs::write(dir.join(format!("{pid}.json")), body).unwrap();
        put(4101, &format!(r#"{{"pid":4101,"sessionId":"{id}","cwd":"/x","kind":"interactive"}}"#));
        assert_eq!(claude_session_id(&home, 4101, None).as_deref(), Some(id));
        // an upper-case UUID comes back lowercased
        put(4102, &format!(r#"{{"pid":4102,"sessionId":"{}"}}"#, id.to_ascii_uppercase()));
        assert_eq!(claude_session_id(&home, 4102, None).as_deref(), Some(id));
        // not a UUID: a name, a path, a UUID with more after it, a number
        for (pid, bad) in [(4103, r#""my-session""#), (4104, r#""../../etc/passwd""#), (4105, &format!(r#""{id} x""#)), (4106, "12")] {
            put(pid, &format!(r#"{{"pid":{pid},"sessionId":{bad}}}"#));
            assert_eq!(claude_session_id(&home, pid, None), None, "{bad}");
        }
        // the file names another process, or none
        put(4107, &format!(r#"{{"pid":4999,"sessionId":"{id}"}}"#));
        assert_eq!(claude_session_id(&home, 4107, None), None);
        put(4108, &format!(r#"{{"pid":"4108","sessionId":"{id}"}}"#));
        assert_eq!(claude_session_id(&home, 4108, None), None);
        put(4109, &format!(r#"{{"sessionId":"{id}"}}"#));
        assert_eq!(claude_session_id(&home, 4109, None), None);
        // missing
        assert_eq!(claude_session_id(&home, 4110, None), None);
        // malformed: not JSON, cut short, not an object
        for (pid, body) in [(4111, "not json"), (4112, &format!(r#"{{"pid":4112,"sessionId":"{id}""#)), (4113, "[4113]")] {
            put(pid, body);
            assert_eq!(claude_session_id(&home, pid, None), None, "{body}");
        }
        // a folder in the file's place, an oversized file
        std::fs::create_dir_all(dir.join("4114.json")).unwrap();
        assert_eq!(claude_session_id(&home, 4114, None), None);
        put(4115, &format!(r#"{{"pid":4115,"sessionId":"{id}","pad":"{}"}}"#, "x".repeat(70 * 1024)));
        assert_eq!(claude_session_id(&home, 4115, None), None);
        // a link in the file's place is not followed
        #[cfg(unix)]
        {
            std::os::unix::fs::symlink(dir.join("4101.json"), dir.join("4116.json")).unwrap();
            assert_eq!(claude_session_id(&home, 4116, None), None);
        }
        // only an interactive session's record counts (a `claude -p` a hook or the status line runs has another kind);
        // a record without the field still does
        put(4117, &format!(r#"{{"pid":4117,"sessionId":"{id}","kind":"sdk-cli"}}"#));
        assert_eq!(claude_session_id(&home, 4117, None), None);
        put(4118, &format!(r#"{{"pid":4118,"sessionId":"{id}","kind":7}}"#));
        assert_eq!(claude_session_id(&home, 4118, None), None);
        // a record whose process start is not the live process's: a crashed Claude Code's, its pid reused
        let at = lstart_secs("Tue Nov 24 08:40:43 2026").unwrap();
        put(4119, &format!(r#"{{"pid":4119,"sessionId":"{id}","kind":"interactive","procStart":"Tue Nov 24 08:40:43 2026"}}"#));
        assert_eq!(claude_session_id(&home, 4119, Some(at)).as_deref(), Some(id));
        assert_eq!(claude_session_id(&home, 4119, Some(at + 1)).as_deref(), Some(id), "a second either way");
        assert_eq!(claude_session_id(&home, 4119, Some(at + 3600)), None);
        assert_eq!(claude_session_id(&home, 4119, None).as_deref(), Some(id), "the live start unknown");
        // a start in a form this does not read is not compared
        put(4120, &format!(r#"{{"pid":4120,"sessionId":"{id}","procStart":"12345678"}}"#));
        assert_eq!(claude_session_id(&home, 4120, Some(at)).as_deref(), Some(id));
        let _ = std::fs::remove_dir_all(&home);
    }

    /// `ps -o lstart` as Claude Code records it, read as UTC; nothing else.
    #[test]
    fn a_recorded_process_start_reads_as_utc_seconds() {
        assert_eq!(lstart_secs("Thu Jan  1 00:00:00 1970"), Some(0));
        assert_eq!(lstart_secs("Tue Nov 24 08:40:43 2026"), Some(1_795_509_643));
        assert_eq!(lstart_secs("Sat Feb 29 12:00:00 2028"), Some(1_835_438_400));
        for bad in ["", "12345678", "Tue Nov 24 08:40 2026", "Tue Foo 24 08:40:43 2026", "Tue Nov 32 08:40:43 2026", "Tue Nov 24 25:00:00 2026", "Tue Nov 24 08:40:43 2026 x"] {
            assert_eq!(lstart_secs(bad), None, "{bad}");
        }
    }

    /// The live start of this process is a moment in the recent past.
    #[cfg(unix)]
    #[test]
    fn a_live_process_start_is_read() {
        let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs() as i64;
        let me = start_secs(std::process::id()).unwrap();
        assert!(me <= now + 1 && me > now - 86_400, "{me} vs {now}");
    }

    /// A process that is not Claude Code names no conversation, even with a record of its own (this test's process).
    #[cfg(unix)]
    #[test]
    fn only_a_foreground_claude_code_is_looked_up() {
        let home = std::env::temp_dir().join(format!("omher-fg-claude-fg-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&home);
        std::fs::create_dir_all(home.join("sessions")).unwrap();
        let me = std::process::id();
        let id = "5d0f3c2a-9b1e-4c7d-8a6f-0e1d2c3b4a59";
        std::fs::write(home.join("sessions").join(format!("{me}.json")), format!(r#"{{"pid":{me},"sessionId":"{id}"}}"#)).unwrap();
        assert_eq!(claude_session_id(&home, me, None).as_deref(), Some(id));
        assert_eq!(claude_conversation(me, &home), None);
        // a Claude Code stand-in (`sh <dir>/claude`) whose record names it
        let bin = home.join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        // Forking sleep can make macOS KERN_PROCARGS2 fail even after a successful probe. Signal
        // readiness from the stand-in itself, then block in the shell's read builtin until wait closes stdin.
        let stand_in = "printf R\nread -r line || exit 0\n";
        let spawn = |inner: Option<std::path::PathBuf>| {
            let mut child = std::process::Command::new("/bin/sh").arg(bin.join("claude")).args(inner)
                .stdin(std::process::Stdio::piped()).stdout(std::process::Stdio::piped()).spawn().unwrap();
            let mut ready = [0];
            std::io::Read::read_exact(&mut child.stdout.take().unwrap(), &mut ready).unwrap();
            assert_eq!(ready, *b"R");
            child
        };
        std::fs::write(bin.join("claude"), stand_in).unwrap();
        let mut claude = spawn(None);
        let pid = claude.id();
        assert_eq!(wait_for(|| Probe::default().agent(pid).map(String::from)).as_deref(), Some("claude"));
        assert_eq!(claude_conversation(pid, &home), None, "no record yet");
        std::fs::write(home.join("sessions").join(format!("{pid}.json")), format!(r#"{{"pid":{pid},"sessionId":"{id}"}}"#)).unwrap();
        assert_eq!(claude_conversation(pid, &home).as_deref(), Some(id));
        assert_eq!(claude_conversation(pid, &home.join("other-home")), None);
        assert!(claude.wait().unwrap().success());
        // a wrapper that is Claude Code by name runs the CLI as its child: the wrapper has no record, the child's
        // counts; once the wrapper has one of its own, that one wins over any under it
        let inner = home.join("inner");
        std::fs::create_dir_all(&inner).unwrap();
        std::fs::write(inner.join("claude"), stand_in).unwrap();
        std::fs::write(bin.join("claude"), "/bin/sh \"$1\"\nexit $?\n").unwrap();
        let mut wrapper = spawn(Some(inner.join("claude")));
        let outer = wrapper.id();
        let child = wait_for(|| children(outer).first().map(|c| c.to_string())).unwrap().parse::<u32>().unwrap();
        assert_eq!(wait_for(|| Probe::default().agent(child).map(String::from)).as_deref(), Some("claude"));
        let other = "00000000-0000-4000-8000-000000000001";
        std::fs::write(home.join("sessions").join(format!("{child}.json")), format!(r#"{{"pid":{child},"sessionId":"{id}"}}"#)).unwrap();
        assert_eq!(claude_conversation(outer, &home).as_deref(), Some(id));
        let own = "ffffffff-ffff-4fff-bfff-ffffffffffff";
        std::fs::write(home.join("sessions").join(format!("{outer}.json")), format!(r#"{{"pid":{outer},"sessionId":"{own}"}}"#)).unwrap();
        assert_eq!(claude_conversation(outer, &home).as_deref(), Some(own), "its own record, not the smallest id");
        // a record that is not an interactive session's (a `claude -p`) is passed over for the next one
        std::fs::write(home.join("sessions").join(format!("{outer}.json")), format!(r#"{{"pid":{outer},"sessionId":"{own}","kind":"sdk-cli"}}"#)).unwrap();
        std::fs::write(home.join("sessions").join(format!("{child}.json")), format!(r#"{{"pid":{child},"sessionId":"{other}","kind":"interactive"}}"#)).unwrap();
        assert_eq!(claude_conversation(outer, &home).as_deref(), Some(other));
        assert!(wrapper.wait().unwrap().success());
        let _ = std::fs::remove_dir_all(&home);
    }
    /// Only Antigravity's own conversation file names a conversation: `<home>/.gemini/antigravity-cli/conversations/
    /// <uuid>.db`, as a plain file in that folder; its companions, other folders, links, other names and homes do not.
    #[test]
    fn an_agy_conversation_is_only_its_own_db_file_in_its_home() {
        let tmp = std::env::temp_dir().join(format!("omher-fg-agy-id-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let home = tmp.join("home");
        let dir = home.join(".gemini/antigravity-cli/conversations");
        std::fs::create_dir_all(&dir).unwrap();
        let id = "1F2E3D4C-5B6A-4978-8695-A4B3C2D1E0F9";
        let low = id.to_ascii_lowercase();
        let file = |rel: &str| {
            let p = home.join(rel);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, "x").unwrap();
            p
        };
        assert_eq!(agy_conversation_id(&home, &file(&format!(".gemini/antigravity-cli/conversations/{id}.db"))).as_deref(), Some(low.as_str()));
        for bad in [
            format!(".gemini/antigravity-cli/conversations/{low}.db-wal"),
            format!(".gemini/antigravity-cli/conversations/{low}.db-shm"),
            format!(".gemini/antigravity-cli/conversations/{low}.jsonl"),
            format!(".gemini/antigravity-cli/conversations/x-{low}.db"),
            format!(".gemini/antigravity-cli/conversations/sub/{low}.db"),
            format!(".gemini/antigravity-cli/brain/{low}/{low}.db"),
            format!(".gemini/antigravity-cli/{low}.db"),
            ".gemini/antigravity-cli/conversation_summaries.db".to_string(),
            ".gemini/antigravity-cli/conversations/1f2e3d4c-5b6a-4978-8695-a4b3c2d1e0f.db".to_string(),
            ".gemini/antigravity-cli/conversations/--yolo.db".to_string(),
            ".gemini/antigravity-cli/conversations/.db".to_string(),
        ] {
            assert_eq!(agy_conversation_id(&home, &file(&bad)), None, "{bad}");
        }
        // the same file under another home, a folder in its place, a file that does not exist
        let other = tmp.join("other");
        std::fs::create_dir_all(other.join(".gemini/antigravity-cli/conversations")).unwrap();
        assert_eq!(agy_conversation_id(&other, &dir.join(format!("{low}.db"))), None);
        std::fs::create_dir_all(dir.join("00000000-0000-4000-8000-000000000001.db")).unwrap();
        assert_eq!(agy_conversation_id(&home, &dir.join("00000000-0000-4000-8000-000000000001.db")), None);
        assert_eq!(agy_conversation_id(&home, &dir.join("00000000-0000-4000-8000-000000000002.db")), None);
        #[cfg(unix)]
        {
            // a link named like a conversation, to a file inside or outside the folder, is not one
            let outside = tmp.join("elsewhere.db");
            std::fs::write(&outside, "x").unwrap();
            let link = dir.join("00000000-0000-4000-8000-000000000003.db");
            std::os::unix::fs::symlink(&outside, &link).unwrap();
            assert_eq!(agy_conversation_id(&home, &link), None);
            let inner = dir.join("00000000-0000-4000-8000-000000000004.db");
            std::os::unix::fs::symlink(dir.join(format!("{id}.db")), &inner).unwrap();
            assert_eq!(agy_conversation_id(&home, &inner), None);
        }
        let _ = std::fs::remove_dir_all(&tmp);
    }

    /// An Antigravity stand-in (`sh <dir>/agy`) holding its conversation file open names that conversation and nothing
    /// else; a process that is not Antigravity, another home, a companion file and an ended process name nothing.
    #[cfg(unix)]
    #[test]
    fn a_running_agy_names_the_conversation_it_holds_open_and_nothing_else() {
        let tmp = std::env::temp_dir().join(format!("omher-fg-agy-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let home = tmp.join("home");
        let dir = home.join(".gemini/antigravity-cli/conversations");
        std::fs::create_dir_all(&dir).unwrap();
        let (a, b) = ("0f1e2d3c-4b5a-4697-8877-665544332211", "9a8b7c6d-5e4f-4a3b-9c2d-1e0f00112233");
        let (fa, fb) = (dir.join(format!("{a}.db")), dir.join(format!("{b}.db")));
        let wal = dir.join(format!("{b}.db-wal"));
        for f in [&fa, &fb, &wal] {
            std::fs::write(f, "x").unwrap();
        }
        let agy = |name: &str, file: &Path| {
            let bin = tmp.join(name);
            std::fs::create_dir_all(&bin).unwrap();
            std::fs::write(bin.join("agy"), "exec 3<\"$1\"\nsleep 30\nexit 0\n").unwrap();
            std::process::Command::new("/bin/sh").arg(bin.join("agy")).arg(file).stdin(std::process::Stdio::null()).spawn().unwrap()
        };
        // two Antigravity processes in the same folder, each with its own conversation open
        let mut one = agy("one", &fa);
        let mut two = agy("two", &fb);
        let mut side = agy("side", &wal);
        for p in [one.id(), two.id(), side.id()] {
            // right after spawn the child can still be the forked test binary (Linux: before its exec of /bin/sh)
            assert_eq!(wait_for(|| Probe::default().agent(p).map(String::from)).as_deref(), Some("agy"));
        }
        assert_eq!(wait_for(|| agy_conversation(one.id(), &home)).as_deref(), Some(a));
        assert_eq!(wait_for(|| agy_conversation(two.id(), &home)).as_deref(), Some(b));
        // only its companion open (no conversation file): nothing
        assert!(wait_for(|| open_paths(side.id()).iter().any(|p| p.ends_with(format!("{b}.db-wal"))).then(String::new)).is_some());
        assert_eq!(agy_conversation(side.id(), &home), None);
        // another home, and a process that is not Antigravity holding a conversation file
        assert_eq!(agy_conversation(one.id(), &tmp.join("other")), None);
        let held = std::fs::File::open(&fa).unwrap();
        assert_eq!(agy_conversation(std::process::id(), &home), None);
        drop(held);
        // an ended process holds nothing
        for c in [&mut one, &mut two, &mut side] {
            let _ = c.kill();
            let _ = c.wait();
        }
        assert_eq!(agy_conversation(one.id(), &home), None);
        let _ = std::fs::remove_dir_all(&tmp);
    }

    /// Only Antigravity's own presence lock file names a conversation: `<home>/.gemini/antigravity-cli/presence/
    /// <uuid>.lock`, as a plain file in that folder; other suffixes, folders, links, names and homes do not.
    #[test]
    fn an_agy_presence_lock_is_only_its_own_lock_file_in_its_home() {
        let tmp = std::env::temp_dir().join(format!("omher-fg-agy-presence-id-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let home = tmp.join("home");
        let dir = home.join(".gemini/antigravity-cli/presence");
        std::fs::create_dir_all(&dir).unwrap();
        let id = "1F2E3D4C-5B6A-4978-8695-A4B3C2D1E0F9";
        let low = id.to_ascii_lowercase();
        let file = |rel: &str| {
            let p = home.join(rel);
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, "x").unwrap();
            p
        };
        assert_eq!(agy_presence_id(&home, &file(&format!(".gemini/antigravity-cli/presence/{id}.lock"))).as_deref(), Some(low.as_str()));
        for bad in [
            format!(".gemini/antigravity-cli/presence/{low}.db"),
            format!(".gemini/antigravity-cli/presence/{low}.lock-wal"),
            format!(".gemini/antigravity-cli/presence/{low}.json"),
            format!(".gemini/antigravity-cli/presence/x-{low}.lock"),
            format!(".gemini/antigravity-cli/presence/sub/{low}.lock"),
            format!(".gemini/antigravity-cli/conversations/{low}.lock"),
            format!(".gemini/antigravity-cli/{low}.lock"),
            ".gemini/antigravity-cli/presence/1f2e3d4c-5b6a-4978-8695-a4b3c2d1e0f.lock".to_string(),
            ".gemini/antigravity-cli/presence/--yolo.lock".to_string(),
            ".gemini/antigravity-cli/presence/.lock".to_string(),
        ] {
            assert_eq!(agy_presence_id(&home, &file(&bad)), None, "{bad}");
        }
        // another home, a directory in its place, a missing file
        let other = tmp.join("other");
        std::fs::create_dir_all(other.join(".gemini/antigravity-cli/presence")).unwrap();
        assert_eq!(agy_presence_id(&other, &dir.join(format!("{low}.lock"))), None);
        std::fs::create_dir_all(dir.join("00000000-0000-4000-8000-000000000001.lock")).unwrap();
        assert_eq!(agy_presence_id(&home, &dir.join("00000000-0000-4000-8000-000000000001.lock")), None);
        assert_eq!(agy_presence_id(&home, &dir.join("00000000-0000-4000-8000-000000000002.lock")), None);
        #[cfg(unix)]
        {
            let outside = tmp.join("elsewhere.lock");
            std::fs::write(&outside, "x").unwrap();
            let link = dir.join("00000000-0000-4000-8000-000000000003.lock");
            std::os::unix::fs::symlink(&outside, &link).unwrap();
            assert_eq!(agy_presence_id(&home, &link), None);
            let inner = dir.join("00000000-0000-4000-8000-000000000004.lock");
            std::os::unix::fs::symlink(dir.join(format!("{id}.lock")), &inner).unwrap();
            assert_eq!(agy_presence_id(&home, &inner), None);
        }
        let _ = std::fs::remove_dir_all(&tmp);
    }

    /// Antigravity's presence lock wins over any open `.db` files (a subagent's `.db` can sort smaller than the main
    /// conversation's), still identifies an idle process whose `.db` is closed, and falls back to `.db` when no lock is
    /// open.
    #[cfg(unix)]
    #[test]
    fn a_running_agy_prefers_its_presence_lock_over_db_files_and_works_when_idle() {
        let tmp = std::env::temp_dir().join(format!("omher-fg-agy-presence-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let home = tmp.join("home");
        let convs = home.join(".gemini/antigravity-cli/conversations");
        let pres = home.join(".gemini/antigravity-cli/presence");
        std::fs::create_dir_all(&convs).unwrap();
        std::fs::create_dir_all(&pres).unwrap();
        let main_id = "9a8b7c6d-5e4f-4a3b-9c2d-1e0f00112233";
        let sub_a = "00000000-1111-4222-8333-444444444444";
        let sub_b = "0f1e2d3c-4b5a-4697-8877-665544332211";
        let lock_file = pres.join(format!("{main_id}.lock"));
        let db_sub_a = convs.join(format!("{sub_a}.db"));
        let db_sub_b = convs.join(format!("{sub_b}.db"));
        for f in [&lock_file, &db_sub_a, &db_sub_b] {
            std::fs::write(f, "x").unwrap();
        }
        // 1. Subagent case: presence lock for main_id + two lexicographically smaller .db files -> presence lock wins
        let bin1 = tmp.join("with-subagents");
        std::fs::create_dir_all(&bin1).unwrap();
        std::fs::write(bin1.join("agy"), "exec 3<\"$1\" 4<\"$2\" 5<\"$3\"\nsleep 30\nexit 0\n").unwrap();
        let mut with_subs = std::process::Command::new("/bin/sh")
            .arg(bin1.join("agy"))
            .arg(&db_sub_a)
            .arg(&db_sub_b)
            .arg(&lock_file)
            .stdin(std::process::Stdio::null())
            .spawn()
            .unwrap();
        // 2. Idle case: only presence lock open, no .db open
        let bin2 = tmp.join("idle");
        std::fs::create_dir_all(&bin2).unwrap();
        std::fs::write(bin2.join("agy"), "exec 3<\"$1\"\nsleep 30\nexit 0\n").unwrap();
        let mut idle = std::process::Command::new("/bin/sh")
            .arg(bin2.join("agy"))
            .arg(&lock_file)
            .stdin(std::process::Stdio::null())
            .spawn()
            .unwrap();
        // 3. Fallback case: only .db open, no presence lock
        let bin3 = tmp.join("fallback");
        std::fs::create_dir_all(&bin3).unwrap();
        std::fs::write(bin3.join("agy"), "exec 3<\"$1\"\nsleep 30\nexit 0\n").unwrap();
        let mut fallback = std::process::Command::new("/bin/sh")
            .arg(bin3.join("agy"))
            .arg(&db_sub_b)
            .stdin(std::process::Stdio::null())
            .spawn()
            .unwrap();
        for p in [with_subs.id(), idle.id(), fallback.id()] {
            assert_eq!(wait_for(|| Probe::default().agent(p).map(String::from)).as_deref(), Some("agy"));
        }
        // wait until all three fds are open on with_subs so we verify lock truly beats smaller .db files
        assert!(wait_for(|| {
            let paths = open_paths(with_subs.id());
            (paths.iter().any(|p| p.ends_with(format!("{sub_a}.db")))
                && paths.iter().any(|p| p.ends_with(format!("{sub_b}.db")))
                && paths.iter().any(|p| p.ends_with(format!("{main_id}.lock"))))
            .then(String::new)
        })
        .is_some());
        assert_eq!(agy_conversation(with_subs.id(), &home).as_deref(), Some(main_id));
        assert_eq!(wait_for(|| agy_conversation(idle.id(), &home)).as_deref(), Some(main_id));
        assert_eq!(wait_for(|| agy_conversation(fallback.id(), &home)).as_deref(), Some(sub_b));
        for c in [&mut with_subs, &mut idle, &mut fallback] {
            let _ = c.kill();
            let _ = c.wait();
        }
        let _ = std::fs::remove_dir_all(&tmp);
    }

    /// Not a check on its own: with `OMHER_FG_STAND_IN` set, the copy of this test binary that
    /// [`an_agy_that_replaced_itself_while_running_still_names_its_conversation`] starts holds that file open for 30 s.
    #[cfg(unix)]
    #[test]
    fn stand_in_holds_a_file_open() {
        let Some(path) = std::env::var_os("OMHER_FG_STAND_IN") else { return };
        let _held = std::fs::File::open(path).unwrap();
        std::thread::sleep(std::time::Duration::from_secs(30));
    }

    /// A native Antigravity stand-in (a copy of this test binary named `agy`) whose program is moved aside to
    /// `agy.<digits>.old` and then deleted while it runs, as agy 1.5.20's self-update does: it is still Antigravity
    /// and still names the conversation it holds open, at every step. The same stand-in under another name, deleted
    /// the same way, is no agent: the fallback goes through the same allow-list and nothing looser.
    #[cfg(unix)]
    #[test]
    fn an_agy_that_replaced_itself_while_running_still_names_its_conversation() {
        let tmp = std::env::temp_dir().join(format!("omher-fg-agy-old-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let home = tmp.join("home");
        let dir = home.join(".gemini/antigravity-cli/conversations");
        std::fs::create_dir_all(&dir).unwrap();
        let id = "5d4c3b2a-1f0e-4d9c-8b7a-695847362514";
        let conv = dir.join(format!("{id}.db"));
        std::fs::write(&conv, "x").unwrap();
        let start = |name: &str| {
            let bin = tmp.join(name);
            std::fs::create_dir_all(&bin).unwrap();
            let exe = bin.join(name);
            crate::test_program::copy(&std::env::current_exe().unwrap(), &exe);
            let child = std::process::Command::new(&exe)
                .args(["fg::tests::stand_in_holds_a_file_open", "--exact", "--test-threads=1", "--quiet"])
                .env("OMHER_FG_STAND_IN", &conv)
                .stdin(std::process::Stdio::null())
                .stdout(std::process::Stdio::null())
                .spawn()
                .unwrap();
            (child, exe)
        };
        let (mut agy, exe) = start("agy");
        let pid = agy.id();
        let holds = || open_paths(pid).iter().any(|p| p.ends_with(format!("{id}.db"))).then(String::new);
        assert!(wait_for(holds).is_some(), "the stand-in never opened its conversation");
        assert_eq!(Probe::default().agent(pid), Some("agy"), "as started");
        assert_eq!(agy_conversation(pid, &home).as_deref(), Some(id));
        // the update moves the running program aside, then deletes it
        let old = exe.with_file_name("agy.1795942766518808000.old");
        std::fs::rename(&exe, &old).unwrap();
        assert_eq!(Probe::default().agent(pid), Some("agy"), "moved aside");
        assert_eq!(agy_conversation(pid, &home).as_deref(), Some(id));
        std::fs::remove_file(&old).unwrap();
        let mut gone = [0u8; 4096];
        if cfg!(target_os = "macos") {
            assert_eq!(exe_path(pid, &mut gone), None, "macOS names no program for a deleted one");
        }
        assert_eq!(Probe::default().agent(pid), Some("agy"), "deleted");
        assert_eq!(agy_conversation(pid, &home).as_deref(), Some(id));
        // another program deleted the same way stays no agent
        let (mut other, other_exe) = start("notagy");
        let opid = other.id();
        assert!(wait_for(|| open_paths(opid).iter().any(|p| p.ends_with(format!("{id}.db"))).then(String::new)).is_some());
        std::fs::remove_file(&other_exe).unwrap();
        assert_eq!(Probe::default().agent(opid), None);
        assert_eq!(agy_conversation(opid, &home), None);
        for c in [&mut agy, &mut other] {
            let _ = c.kill();
            let _ = c.wait();
        }
        // an ended process is nothing, by either path
        assert_eq!(Probe::default().agent(pid), None);
        let _ = std::fs::remove_dir_all(&tmp);
    }

    #[test]
    fn a_front_tree_is_known_whole_or_not_at_all() {
        // 10 the shell, 11 the ssh it runs, 12 ssh's helper; 13 another tree; 14 an old process with a reused parent pid
        let all = [(10, 1), (11, 10), (12, 11), (13, 1), (14, 10)];
        let image = |pid: u32| match pid {
            10 => Some(("C:\\Windows\\System32\\cmd.exe".to_string(), 100)),
            11 => Some(("C:\\Windows\\System32\\OpenSSH\\ssh.exe".to_string(), 110)),
            12 => Some(("C:\\tools\\helper.exe".to_string(), 120)),
            13 => Some(("C:\\other.exe".to_string(), 50)),
            14 => Some(("C:\\old.exe".to_string(), 90)),
            _ => None,
        };
        let names = front_tree(10, &all, image).unwrap();
        assert_eq!(names.len(), 3, "{names:?}");
        assert!(names[1].ends_with("ssh.exe") && names[2].ends_with("helper.exe"));
        // a child that cannot be read, or the session's own program, gives no answer
        let hidden = |pid: u32| if pid == 12 { None } else { image(pid) };
        assert_eq!(front_tree(10, &all, hidden), None);
        assert_eq!(front_tree(99, &all, image), None);
        // a tree of FRONT_MAX processes is not known whole
        let wide: Vec<(u32, u32)> = (0..FRONT_MAX as u32).map(|i| (100 + i, 10)).collect();
        let any = |pid: u32| Some((format!("p{pid}.exe"), 200));
        assert_eq!(front_tree(10, &wide, any), None);
        assert_eq!(front_tree(10, &wide[..FRONT_MAX - 2], any).map(|v| v.len()), Some(FRONT_MAX - 1));
    }

    #[cfg(unix)]
    #[test]
    fn a_process_tree_names_its_program_and_the_child_it_runs() {
        // a shell that runs `sleep` as its child (the `; :` keeps it from replacing itself with `sleep`)
        let mut sh = std::process::Command::new("/bin/sh").args(["-c", "sleep 5; :"]).spawn().unwrap();
        let mut names = Vec::new();
        for _ in 0..100 {
            names = front_programs(sh.id()).unwrap_or_default();
            // Between fork and exec the child still has the shell's name.
            if names.iter().any(|n| n.ends_with("/sleep")) {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        assert!(names.first().is_some_and(|n| n.ends_with("sh")), "{names:?}");
        assert!(names.iter().any(|n| n.ends_with("/sleep")), "{names:?}");
        let _ = sh.kill();
        let _ = sh.wait();
        assert_eq!(front_programs(u32::MAX >> 1), None, "a process that is not there");
    }

    #[cfg(unix)]
    #[test]
    fn only_a_refused_read_makes_the_tree_unknown() {
        assert!(refused(Some(libc::EPERM)) && refused(Some(libc::EACCES)));
        for gone in [Some(libc::ESRCH), Some(libc::ENOENT), Some(0), None] {
            assert!(!refused(gone), "{gone:?}");
        }
    }
}
