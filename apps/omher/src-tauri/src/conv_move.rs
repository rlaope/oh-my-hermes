//! Continue a TERMINALS Claude Code conversation on another computer (BOUNDARY rule 70): the conversation's own file
//! goes, over the person's own `ssh`, to a computer of Remote machines (rule 31), into the one folder Claude Code there
//! resumes it from, and a terminal row on that computer (rule 68) runs Claude Code's own `--resume` with its id.
//!
//! What Claude Code itself documents, and this module relies on (read, not run: no real CLI turn is started here):
//! - "By default, Claude Code stores transcripts as JSONL at `~/.claude/projects/<project>/<session-id>.jsonl`, where
//!   `<project>` is your working directory path with non-alphanumeric characters replaced by `-`. For a working
//!   directory whose converted name exceeds 200 characters, Claude Code truncates the name to 200 characters and appends
//!   a hash of the full path" (code.claude.com/docs/en/sessions, Where transcripts are stored). So the folder there is
//!   `past_chats::claude_slug` of the same working folder, and a name over 200 characters (whose hash omher does not
//!   make) is refused.
//! - "`--resume`, `-r`: Resume a specific session by ID or name" and "Claude Code looks for the ID in this order: 1. The
//!   current project directory and its git worktrees 2. Every other project on this machine" (cli-reference,
//!   sessions). The row there starts in that folder, so the copy in its project folder is the one found first.
//! - "If you resume the same session in two terminals ... both write to one transcript" (sessions): the row here is
//!   stopped before its file is read, and a file of that id already there is never overwritten.
//! - "To keep the home-directory files somewhere else, set `CLAUDE_CONFIG_DIR`; Claude Code then stores your settings,
//!   session history, and plugins there instead" (settings): a computer whose `ssh` login sets it is refused, and the
//!   row there starts Claude Code with it unset, so the folder written is the folder read.
//! - "Claude Code saves checkpoints with the conversation ... Rewinding to a checkpoint whose snapshots are gone can fail
//!   with `No files were restored`" (checkpointing): only the conversation goes; file snapshots, saved tool output and
//!   the to-do list stay here, and the dialog says so.
//!
//! Every remote command is one constant POSIX `sh` script with only checked values put in: the conversation id (a
//! lowercase UUID), its project folder's name (`claude_slug`: letters, digits and `-`), the size and hash made here, and
//! the working folder, quoted by `peers::sh_quote` after [`valid_folder`] checked it. Before each `ssh`, rule 68's
//! `ssh -G` look runs with every word of it.
use std::ffi::OsStr;
use std::fs::File;
use std::io::{BufRead, BufReader, Read};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::Value;

use crate::peers::{sh_quote, valid_host, valid_port};
use crate::rterm::{NO_TMUX, SESSION_PREFIX, TMUX_DIRS};

/// The largest conversation file that is moved (kasaterm's own cap for one transcript, 512 MiB).
pub const MAX_BYTES: u64 = 512 * 1024 * 1024;
/// Claude Code keeps a project folder's name whole up to this many characters (sessions docs).
pub const SLUG_MAX: usize = 200;
/// The longest working folder taken.
pub const FOLDER_MAX: usize = 1024;
/// How long the check there may take, connect included.
pub const CHECK_WAIT: Duration = Duration::from_secs(30);
/// How long the copy may take, connect included (512 MiB at about 600 KB/s).
pub const COPY_WAIT: Duration = Duration::from_secs(15 * 60);
/// What the remote commands add to the `PATH` an `ssh` command gets (no profile runs for it): Claude Code's own
/// installer's folder, then rule 68's folders for tmux.
pub const CLI_DIRS: &str = "$HOME/.local/bin";
/// Bytes of the remote command's output kept (the check prints one line).
const OUT_MAX: usize = 4096;
/// How long the local program may take to end once stopped, after `sessions.rs`'s own grace.
pub const STOP_WAIT: Duration = Duration::from_secs(3);

/// The remote commands' own exit codes. 97 is rule 68's: tmux is not there.
/// `~/.claude/projects` or the project folder there is a link or not owned by the person who logged in.
pub const NOT_YOURS: i32 = 89;
pub const NO_CLAUDE: i32 = 90;
pub const CONFIG_DIR_SET: i32 = 91;
pub const NO_PROJECTS: i32 = 92;
pub const NOT_SAME_FOLDER: i32 = 93;
pub const ALREADY_THERE: i32 = 94;
pub const NO_VERSION: i32 = 95;
pub const NO_HASH: i32 = 96;
pub const WRITE_FAILED: i32 = 98;
pub const ARRIVED_WRONG: i32 = 99;

/// The line the check prints before Claude Code's own version line.
const CHECK_MARK: &str = "omher-move-check ";
/// The line the copy prints once the file is in place.
const DONE_MARK: &str = "omher-move-done";

/// Why a check or a move did not go through, for the page to word in the person's language (rule 70): a fixed `code`
/// (one per reason below; `other` for anything else, a refusal of rule 68's look or of the host included), the values
/// the wording needs, the English line (`why`, shown as it is for a code the page does not know), whether the shell
/// stopped the row's terminal before it refused (`stopped`: set by `lib.rs` `move_send`) and whether the copy may
/// have landed there all the same (`maybeThere`: a failure after the file began to stream).
#[derive(Serialize, Debug, Clone, PartialEq)]
pub struct Refusal {
    pub code: &'static str,
    pub why: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub folder: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub here: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub there: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mb: Option<u64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub line: Option<String>,
    pub stopped: bool,
    #[serde(rename = "maybeThere")]
    pub maybe_there: bool,
}

impl Refusal {
    pub fn new(code: &'static str, why: impl Into<String>) -> Self {
        Refusal { code, why: why.into(), folder: None, here: None, there: None, mb: None, line: None, stopped: false, maybe_there: false }
    }
    fn folder(mut self, f: &str) -> Self {
        self.folder = Some(shown_folder(f));
        self
    }
}

/// Anything else (a host omher cannot use, rule 68's look, `ssh` missing): `other`, its English line kept.
impl From<String> for Refusal {
    fn from(why: String) -> Self {
        Refusal::new("other", why)
    }
}
impl From<&str> for Refusal {
    fn from(why: &str) -> Self {
        Refusal::new("other", why)
    }
}
impl std::fmt::Display for Refusal {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.why)
    }
}
impl std::ops::Deref for Refusal {
    type Target = str;
    fn deref(&self) -> &str {
        &self.why
    }
}
impl PartialEq<&str> for Refusal {
    fn eq(&self, other: &&str) -> bool {
        self.why == *other
    }
}

/// One move at a time, from the dialog's Move to its end.
static MOVING: AtomicBool = AtomicBool::new(false);

// ---------------------------------------------------------------------------------------------
// Pure parts
// ---------------------------------------------------------------------------------------------

/// A Claude Code conversation id: a UUID in lower case, as Claude Code writes it. The only id put into a command.
pub fn valid_conv_id(id: &str) -> bool {
    crate::sessions::is_uuid(id) && !id.bytes().any(|b| b.is_ascii_uppercase())
}

/// A working folder a Mac or Linux computer can have and the commands can carry: absolute, at most [`FOLDER_MAX`]
/// bytes, not `/` itself, no empty, `.` or `..` part, no trailing `/`, no control character, no `\` (which a shell
/// other than `sh` reads differently inside quotes) and no `!` (which a csh or tcsh login shell there reads as a history
/// command even inside single quotes). A Windows folder (`C:\...`) is never one.
pub fn valid_folder(cwd: &str) -> bool {
    cwd.len() <= FOLDER_MAX
        && cwd.len() > 1
        && cwd.starts_with('/')
        && !cwd.ends_with('/')
        && !cwd.chars().any(|c| c.is_control() || c == '\\' || c == '!')
        && cwd[1..].split('/').all(|p| !p.is_empty() && p != "." && p != "..")
}

/// The project folder Claude Code keeps `cwd`'s conversations in, under `projects/`: [`crate::past_chats::claude_slug`],
/// when `cwd` is a [`valid_folder`] and that name is whole (at most [`SLUG_MAX`] characters).
pub fn project_dir(cwd: &str) -> Option<String> {
    if !valid_folder(cwd) {
        return None;
    }
    let slug = crate::past_chats::claude_slug(cwd);
    (slug.len() <= SLUG_MAX && slug.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')).then_some(slug)
}

/// The `PATH` line every remote command starts with.
fn path_line() -> String {
    format!("PATH=\"$PATH:{CLI_DIRS}:{TMUX_DIRS}\"")
}

/// A sha256 in lower-case hex.
fn valid_sha(h: &str) -> bool {
    h.len() == 64 && h.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// The check, read-only, on the other computer: tmux and Claude Code are there, neither `CLAUDE_CONFIG_DIR` nor
/// `CLAUDE_CODE_PROJECT_DIR_NAME` is set for an `ssh` login, `~/.claude/projects` is a folder (Claude Code ran there)
/// that is not a link and is the person's own (`-O`), and so is the project folder when it is there, the same working
/// folder exists at the same path (`pwd -P`: not through a link, since Claude Code keys by the resolved folder), no file
/// of this conversation is in its project folder there, a sha256 tool is there, and Claude Code's version. The script
/// writes nothing; what `claude --version` itself does there is Claude Code's.
pub fn check_script(cwd: &str, id: &str) -> Option<String> {
    let slug = project_dir(cwd)?;
    if !valid_conv_id(id) {
        return None;
    }
    Some(format!(
        "{path}; command -v tmux >/dev/null 2>&1 || exit {NO_TMUX}; command -v claude >/dev/null 2>&1 || exit {NO_CLAUDE}; \
[ -z \"${{CLAUDE_CONFIG_DIR-}}\" ] && [ -z \"${{CLAUDE_CODE_PROJECT_DIR_NAME-}}\" ] || exit {CONFIG_DIR_SET}; \
p=\"$HOME/.claude/projects\"; [ -d \"$p\" ] || exit {NO_PROJECTS}; {{ [ ! -L \"$p\" ] && [ -O \"$p\" ]; }} || exit {NOT_YOURS}; \
s=\"$p/{slug}\"; if [ -e \"$s\" ] || [ -L \"$s\" ]; then {{ [ -d \"$s\" ] && [ ! -L \"$s\" ] && [ -O \"$s\" ]; }} || exit {NOT_YOURS}; fi; \
d={dir}; [ -d \"$d\" ] && [ \"$(cd -- \"$d\" 2>/dev/null && pwd -P)\" = \"$d\" ] || exit {NOT_SAME_FOLDER}; \
f=\"$s/{id}.jsonl\"; if [ -e \"$f\" ] || [ -L \"$f\" ]; then exit {ALREADY_THERE}; fi; \
{{ command -v sha256sum || command -v shasum; }} >/dev/null 2>&1 || exit {NO_HASH}; \
v=$(claude --version 2>/dev/null) || exit {NO_VERSION}; printf '{CHECK_MARK}%s\\n' \"$v\"",
        path = path_line(),
        dir = sh_quote(cwd),
    ))
}

/// The copy on the other computer: the same environment and ownership checks as [`check_script`] (only into
/// `~/.claude/projects` and a project folder that are the person's own and not links); the file comes on stdin into a
/// temporary name beside its place (owner-only, umask 077; the project folder made, owner-only, only when it is
/// missing), its size and sha256 there must be `bytes` and `sha` or it is removed, and it is linked into place with
/// `ln`, which refuses a name that exists (so a conversation file there is never overwritten, even one that came after
/// the check), then the temporary name goes. A failure, a dropped connection or a signal before `ln` removes the
/// temporary file and the project folder when this run made it (`rmdir`: only while empty); after `ln` the trap is
/// cleared, so a signal there ends the script without a "nothing kept" exit (the file is in place: `send` then says it
/// may be there). Nothing else is written.
pub fn copy_script(cwd: &str, id: &str, bytes: u64, sha: &str) -> Option<String> {
    let slug = project_dir(cwd)?;
    if !valid_conv_id(id) || !valid_sha(sha) || bytes == 0 || bytes > MAX_BYTES {
        return None;
    }
    Some(format!(
        "{path}; umask 077; [ -z \"${{CLAUDE_CONFIG_DIR-}}\" ] && [ -z \"${{CLAUDE_CODE_PROJECT_DIR_NAME-}}\" ] || exit {CONFIG_DIR_SET}; \
p=\"$HOME/.claude/projects\"; [ -d \"$p\" ] || exit {NO_PROJECTS}; {{ [ ! -L \"$p\" ] && [ -O \"$p\" ]; }} || exit {NOT_YOURS}; \
s=\"$p/{slug}\"; f=\"$s/{id}.jsonl\"; t=\"$s/.{id}.jsonl.omher-part\"; m=; \
if [ -e \"$f\" ] || [ -L \"$f\" ]; then exit {ALREADY_THERE}; fi; \
if [ -e \"$s\" ] || [ -L \"$s\" ]; then {{ [ -d \"$s\" ] && [ ! -L \"$s\" ] && [ -O \"$s\" ]; }} || exit {NOT_YOURS}; else mkdir -- \"$s\" || exit {WRITE_FAILED}; m=1; fi; \
fail() {{ rm -f -- \"$t\"; if [ -n \"$m\" ]; then rmdir -- \"$s\" 2>/dev/null; fi; exit \"$1\"; }}; \
trap 'fail {WRITE_FAILED}' HUP INT TERM PIPE; rm -f -- \"$t\"; ( set -C; cat > \"$t\" ) || fail {WRITE_FAILED}; \
n=$(wc -c < \"$t\" | tr -d ' '); h=$( {{ sha256sum < \"$t\" 2>/dev/null || shasum -a 256 < \"$t\" 2>/dev/null; }} | cut -c1-64); \
if [ \"$n\" != {bytes} ] || [ \"$h\" != {sha} ]; then fail {ARRIVED_WRONG}; fi; \
ln -- \"$t\" \"$f\" 2>/dev/null || {{ if [ -e \"$f\" ]; then fail {ALREADY_THERE}; fi; fail {WRITE_FAILED}; }}; \
trap - HUP INT TERM PIPE; rm -f -- \"$t\"; echo {DONE_MARK}",
        path = path_line(),
    ))
}

/// What tmux runs in the new session there: Claude Code with `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_PROJECT_DIR_NAME`
/// unset (an existing tmux server's environment can hold either; the folder read is then the one the copy wrote), in
/// the working folder, continuing conversation `id`; once it ends, the person's login shell in that folder. Run by `sh`
/// whatever tmux's own shell is.
pub fn resume_inner(cwd: &str, id: &str) -> Option<String> {
    if !valid_folder(cwd) || !valid_conv_id(id) {
        return None;
    }
    Some(format!(
        "{path}; unset CLAUDE_CONFIG_DIR CLAUDE_CODE_PROJECT_DIR_NAME; cd -- {dir} || exit 1; claude --resume {id}; exec \"${{SHELL:-/bin/sh}}\" -l",
        path = path_line(),
        dir = sh_quote(cwd),
    ))
}

/// The remote command of a moved conversation's terminal row: rule 68's script (tmux on the `PATH` or in its folders,
/// else exit 97), whose tmux attaches to `omher-<link>` or makes it running [`resume_inner`] through `sh -c`. With
/// `-A`, a session that is still there (a dropped connection, an omher restart) is attached to and nothing runs again.
pub fn start_command(link: &str, cwd: &str, id: &str) -> Option<String> {
    let inner = resume_inner(cwd, id)?;
    let tmux = format!("exec tmux new-session -A -s {SESSION_PREFIX}{link} {}", sh_quote(&format!("sh -c {}", sh_quote(&inner))));
    crate::rterm::script(link, &tmux).map(|s| format!("sh -c {}", sh_quote(&s)))
}

/// rule 68's start argv with [`start_command`] in place of the plain attach.
pub fn start_args(host: &str, port: Option<u16>, link: &str, cwd: &str, id: &str) -> Option<Vec<String>> {
    if !valid_host(host) || !valid_port(port) {
        return None;
    }
    let cmd = start_command(link, cwd, id)?;
    let mut a = Vec::new();
    crate::rterm::options(&mut a);
    a.extend(["-t", "-x", "-a"].map(String::from));
    crate::rterm::target_words(&mut a, host, port);
    a.push(cmd);
    Some(a)
}

/// The argv after `ssh` for the check or the copy: rule 68's options, no terminal (`-T`), no X11 or agent forwarding,
/// the checked host and port, and `sh -c '<script>'`.
pub fn ssh_args(host: &str, port: Option<u16>, script: &str) -> Option<Vec<String>> {
    if !valid_host(host) || !valid_port(port) {
        return None;
    }
    let mut a = Vec::new();
    crate::rterm::options(&mut a);
    a.extend(["-T", "-x", "-a"].map(String::from));
    crate::rterm::target_words(&mut a, host, port);
    a.push(format!("sh -c {}", sh_quote(script)));
    Some(a)
}

/// `major.minor.patch` at the start of `text` (`2.1.332 (Claude Code)`), as numbers.
pub fn parse_version(text: &str) -> Option<(u64, u64, u64)> {
    let word = text.split_whitespace().next()?;
    let mut parts = word.splitn(3, '.');
    let n = |p: Option<&str>| p.and_then(|x| x.split(|c: char| !c.is_ascii_digit()).next()).filter(|x| !x.is_empty()).and_then(|x| x.parse::<u64>().ok());
    Some((n(parts.next())?, n(parts.next())?, n(parts.next())?))
}

fn shown((a, b, c): (u64, u64, u64)) -> String {
    format!("{a}.{b}.{c}")
}

/// Why the remote command's exit code `code` (`None`: a signal) stops the move, in the person's words, or `None` for 0.
pub fn remote_refusal(code: Option<i32>, cwd: &str, last: &str) -> Option<Refusal> {
    Some(match code {
        Some(0) => return None,
        Some(c) if c == NO_TMUX as i32 => Refusal::new("no_tmux", "tmux is not on that computer"),
        Some(NO_CLAUDE) => Refusal::new("no_claude", "Claude Code is not on that computer (looked for on the PATH an ssh command gets and in ~/.local/bin)"),
        Some(CONFIG_DIR_SET) => Refusal::new("config_dir", "CLAUDE_CONFIG_DIR or CLAUDE_CODE_PROJECT_DIR_NAME is set for ssh logins on that computer; omher writes a conversation only into ~/.claude/projects there"),
        Some(NOT_YOURS) => Refusal::new("not_yours", "~/.claude/projects, or this project's folder in it, on that computer is a link or not a folder of your own; omher writes a conversation only into a folder of your own there"),
        Some(NO_PROJECTS) => Refusal::new("no_projects", "Claude Code has not run on that computer yet (no ~/.claude/projects there); run it there once first"),
        Some(NOT_SAME_FOLDER) => Refusal::new("not_same_folder", format!("{cwd} is not a folder on that computer at that same path; Claude Code there finds the conversation only in the same folder, so clone or move the project to that path there first")).folder(cwd),
        Some(ALREADY_THERE) => Refusal::new("already_there", "that computer already has a file of this conversation (perhaps from an earlier move); omher never overwrites it: continue it there, or remove that file there first"),
        Some(NO_VERSION) => Refusal::new("no_version", "Claude Code on that computer did not say its version"),
        Some(NO_HASH) => Refusal::new("no_hash", "that computer has neither sha256sum nor shasum, so the copy could not be checked there"),
        Some(WRITE_FAILED) => Refusal::new("write_failed", "the conversation could not be written on that computer; nothing of it was kept there"),
        Some(ARRIVED_WRONG) => Refusal::new("arrived_wrong", "the copy on that computer did not match this file (its size or hash); nothing of it was kept there"),
        // 128 + a signal's number: the script there was ended by a signal, reported by a login shell that ran it in a
        // child and waited (dash: "Terminated", exit 143); one that execs it ends by the signal itself (`ssh`: 255)
        Some(c) if is_signal_exit(c) => Refusal::new("signal", format!("the copy on that computer was ended by a signal (exit {c})")),
        _ => {
            let line = crate::forward::failure_line(&[last.to_string()], "ssh could not reach that computer");
            let mut r = Refusal::new("ssh", line.clone());
            r.line = Some(line);
            r
        }
    })
}

/// An exit status a shell gives a child that a signal ended: 128 and the signal's number. The scripts' own codes are
/// below 128, and `ssh`'s own failure is 255.
pub fn is_signal_exit(code: i32) -> bool {
    (129..=192).contains(&code)
}

/// The version line the check printed, checked against the version that wrote the conversation (`here`): Claude Code
/// there must be the same or newer, since an older one may not read what a newer one wrote.
pub fn check_outcome(out: &str, here: (u64, u64, u64)) -> Result<(u64, u64, u64), Refusal> {
    let line = out.lines().rev().find_map(|l| l.strip_prefix(CHECK_MARK)).ok_or_else(|| Refusal::new("no_check", "that computer did not answer the check"))?;
    let there = parse_version(line).ok_or_else(|| Refusal::new("no_version", "Claude Code on that computer did not say its version"))?;
    if there < here {
        let mut r = Refusal::new("older", format!("Claude Code on that computer is {}, older than the {} that wrote this conversation; update it there first", shown(there), shown(here)));
        r.here = Some(shown(here));
        r.there = Some(shown(there));
        return Err(r);
    }
    Ok(there)
}

/// The shell's own tie between the row and the conversation asked for (rule 70): the conversation this computer's
/// shell started the row's Claude Code with (`recorded`, its `--session-id` or `--resume`) must be `conv`, and Claude
/// Code's own list, run now (`listed`), must show a session in the row's process tree (`tree`) holding `conv` (after a
/// `/clear` or `/resume` there it holds another). A list that did not answer, or no session of the row in it, is a
/// "cannot tell": refused.
pub fn bound(recorded: Option<&str>, conv: &str, listed: Option<&[crate::agent_state::Listed]>, tree: &[u32]) -> Result<(), Refusal> {
    started_with(recorded, conv)?;
    let listed = listed.ok_or_else(|| Refusal::new("list_silent", "Claude Code's own list of its sessions did not answer, so omher cannot tell which conversation this row holds"))?;
    let mine: Vec<&crate::agent_state::Listed> = listed.iter().filter(|l| l.pid.is_some_and(|p| tree.contains(&p))).collect();
    if mine.is_empty() {
        return Err(Refusal::new("list_missing", "Claude Code's own list does not show this row's session, so omher cannot tell which conversation it holds"));
    }
    if mine.iter().any(|l| !l.session_id.eq_ignore_ascii_case(conv)) {
        return Err(Refusal::new("now_other", "this row's Claude Code now holds another conversation (after /clear or /resume)"));
    }
    Ok(())
}

/// The first half of [`bound`], all the dialog's check needs: this shell started the row's Claude Code with `conv`.
pub fn started_with(recorded: Option<&str>, conv: &str) -> Result<(), Refusal> {
    let recorded = recorded.ok_or_else(|| Refusal::new("unknown_start", "omher does not know which conversation this row's Claude Code was started with; Restart it here once, then move it"))?;
    if !recorded.eq_ignore_ascii_case(conv) {
        return Err(Refusal::new("other_conv", "this row's Claude Code was started with another conversation"));
    }
    Ok(())
}

/// After the row stopped: Claude Code's own list, run again now, must not show `conv` open anywhere on this computer (a
/// listed session whose process still lives, `alive`); a list that did not answer is a "cannot tell": refused.
pub fn not_open(listed: Option<&[crate::agent_state::Listed]>, conv: &str, alive: impl Fn(u32) -> bool) -> Result<(), Refusal> {
    let listed = listed.ok_or_else(|| Refusal::new("open_silent", "Claude Code's own list of its sessions did not answer, so omher cannot tell whether this conversation is open elsewhere"))?;
    if listed.iter().any(|l| l.session_id.eq_ignore_ascii_case(conv) && l.pid.is_none_or(&alive)) {
        return Err(Refusal::new("open_here", "this conversation is open in another terminal on this computer; close it there first"));
    }
    Ok(())
}

/// Whether process `pid` still runs (unix: `kill(pid, 0)`, which sends nothing; a process of another user answers
/// EPERM and counts as running). Elsewhere every listed session counts as running: refused, never guessed.
pub fn pid_alive(pid: u32) -> bool {
    #[cfg(unix)]
    {
        if pid == 0 || pid > i32::MAX as u32 {
            return true;
        }
        // SAFETY: kill(2) with signal 0 only checks the process; no memory is touched
        let r = unsafe { libc::kill(pid as libc::pid_t, 0) };
        r == 0 || std::io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
    }
    #[cfg(not(unix))]
    {
        let _ = pid;
        true
    }
}

// ---------------------------------------------------------------------------------------------
// This computer's side
// ---------------------------------------------------------------------------------------------

/// The conversation file here, as it will be moved.
#[derive(Debug, Clone, PartialEq)]
pub struct Local {
    pub file: PathBuf,
    /// The folder it ran in, from its own first lines; its project folder's name is that folder's [`project_dir`].
    pub cwd: String,
    pub bytes: u64,
    /// The newest Claude Code version in its last lines.
    pub version: (u64, u64, u64),
}

/// Why a conversation under a link is not moved.
const LINKED: &str = "this conversation's folder is a link; omher moves only a conversation kept in Claude Code's own folders";

/// Open `path` read-only as the agent state reader does: without blocking (a FIFO put there is not waited on) and
/// without following a link; only a regular file is kept.
fn open_plain(path: &Path) -> Result<File, Refusal> {
    let mut open = File::options();
    open.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);
    }
    let f = open.open(path).map_err(|e| Refusal::new("unreadable", format!("could not read the conversation: {e}")))?;
    f.metadata().ok().filter(|m| m.is_file()).ok_or_else(|| Refusal::new("unreadable", "the conversation is not a plain file"))?;
    Ok(f)
}

/// Conversation `id` in Claude home `root` (the row's account's): its one file `projects/<folder>/<id>.jsonl`, a plain
/// file inside `root` (no link), at most [`MAX_BYTES`], whose own first lines name the folder it ran in, whose project
/// folder is exactly that folder's [`project_dir`] (else the name there would differ), and whose last lines name the
/// Claude Code version that wrote them.
pub fn local(root: &Path, id: &str) -> Result<Local, Refusal> {
    if !valid_conv_id(id) {
        return Err(Refusal::new("not_id", "not a Claude Code conversation id"));
    }
    let name = format!("{id}.jsonl");
    let mut found = Vec::new();
    let is_link = |p: &Path| std::fs::symlink_metadata(p).map(|m| m.file_type().is_symlink()).unwrap_or(false);
    // rule 30 refuses a link anywhere under the CLI's folders: the projects folder and the project folder too
    let projects = root.join("projects");
    for e in std::fs::read_dir(&projects).map_err(|_| Refusal::new("unreadable", "Claude Code's conversations folder could not be read"))?.flatten() {
        let p = e.path().join(&name);
        if std::fs::symlink_metadata(&p).is_ok() {
            if is_link(&projects) || is_link(&e.path()) {
                return Err(Refusal::new("linked", LINKED));
            }
            found.push(p);
        }
    }
    let file = match found.as_slice() {
        [one] => one.clone(),
        [] => return Err(Refusal::new("no_file", "this conversation's file is not on this computer")),
        _ => return Err(Refusal::new("two_files", "this conversation has more than one file on this computer")),
    };
    let real = crate::past_chats::inside(root, &file).ok_or_else(|| Refusal::new("linked", "this conversation's file is a link or outside Claude Code's folder"))?;
    let bytes = std::fs::metadata(&real).map_err(|e| Refusal::new("unreadable", e.to_string()))?.len();
    if bytes == 0 {
        return Err(Refusal::new("empty", "this conversation's file is empty"));
    }
    if bytes > MAX_BYTES {
        let mut r = Refusal::new("too_big", format!("this conversation's file is {} MB; omher moves one of at most {} MB", bytes / (1024 * 1024), MAX_BYTES / (1024 * 1024)));
        r.mb = Some(bytes / (1024 * 1024));
        return Err(r);
    }
    let head = crate::past_chats::head(&real);
    let cwd = crate::past_chats::claude_cwd(&head).ok_or_else(|| Refusal::new("no_cwd", "this conversation does not name the folder it ran in"))?.to_string();
    if cwd.starts_with('/') && cwd.contains('!') {
        return Err(Refusal::new("bang", format!("{} has a `!`, which a csh or tcsh login shell on the other computer reads as a history command even inside quotes; omher does not move a conversation of such a folder", shown_folder(&cwd))).folder(&cwd));
    }
    let Some(slug) = project_dir(&cwd) else {
        return Err(if cwd.starts_with('/') {
            Refusal::new("odd_name", format!("{} is a folder whose Claude Code project name another computer would not make the same way (too long, or unusual characters)", shown_folder(&cwd))).folder(&cwd)
        } else {
            Refusal::new("not_posix", format!("{} is not a folder path a Mac or Linux computer can have; Claude Code there finds a conversation only by its folder's path", shown_folder(&cwd))).folder(&cwd)
        });
    };
    let dir = file.parent().and_then(Path::file_name).and_then(OsStr::to_str).unwrap_or("");
    if dir != slug {
        return Err(Refusal::new("renamed", "this conversation is kept under a project name Claude Code would not give its folder on another computer"));
    }
    let version = crate::past_chats::last_part(&real)
        .iter()
        .rev()
        .find_map(|o| o.get("version").and_then(Value::as_str).and_then(parse_version))
        .ok_or_else(|| Refusal::new("no_file_version", "this conversation does not say which Claude Code version wrote it"))?;
    Ok(Local { file: real, cwd, bytes, version })
}

/// sha256 of `f` from its start and how many bytes it had.
fn sha256_of(mut f: File) -> Result<(u64, String), Refusal> {
    use sha2::{Digest, Sha256};
    let mut h = Sha256::new();
    let mut buf = vec![0u8; 256 * 1024];
    let mut n = 0u64;
    loop {
        let got = f.read(&mut buf).map_err(|e| Refusal::new("unreadable", format!("could not read the conversation: {e}")))?;
        if got == 0 {
            break;
        }
        n += got as u64;
        if n > MAX_BYTES {
            return Err(Refusal::new("grew", "this conversation's file grew past the size omher moves"));
        }
        h.update(&buf[..got]);
    }
    Ok((n, crate::bridge::hex(&h.finalize())))
}

// ---------------------------------------------------------------------------------------------
// The other computer's side
// ---------------------------------------------------------------------------------------------

/// What the dialog shows once the check passed.
#[derive(Serialize, Debug, Clone, PartialEq)]
pub struct Checked {
    pub cwd: String,
    pub bytes: u64,
    pub here: String,
    pub there: String,
}

/// rule 68's look (`rterm::looked`: refused for what it names; the later options added when this `ssh` knows them and
/// the very words looked at again), then `ssh` with `script`'s argv: its exit code, what it printed (at most
/// [`OUT_MAX`]) and its last error line. `stdin`: the file streamed to it, else nothing.
fn run(program: &OsStr, host: &str, port: Option<u16>, script: &str, stdin: Option<File>, wait: Duration) -> Result<(Option<i32>, String, String), String> {
    let args = ssh_args(host, port, script).ok_or("not a host omher can use")?;
    let args = crate::rterm::looked(program, args, crate::rterm::LOOK_WAIT.min(wait))?;
    run_ssh(program, &args, stdin, wait)
}

/// The ONE place the check's and the copy's `ssh` is started: fixed argv, no shell here, its own process group, the
/// file (or nothing) on stdin, at most `wait`, at most [`OUT_MAX`] of its output and its last error line kept.
fn run_ssh(program: &OsStr, args: &[String], stdin: Option<File>, wait: Duration) -> Result<(Option<i32>, String, String), String> {
    crate::session_end::may_start()?; // nothing new starts while omher is quitting
    let mut cmd = Command::new(program);
    cmd.args(args).stdin(if stdin.is_some() { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::piped());
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
    }
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    let mut child = cmd.spawn().map_err(|e| {
        if e.kind() == std::io::ErrorKind::NotFound {
            "ssh is not on this computer".to_string()
        } else {
            format!("could not start ssh: {e}")
        }
    })?;
    if let (Some(mut file), Some(mut pipe)) = (stdin, child.stdin.take()) {
        // a write that fails (the other side ended) only ends the copy: the other side's check then says what happened
        thread::spawn(move || {
            let _ = std::io::copy(&mut file, &mut pipe);
        });
    }
    let (tx, rx) = mpsc::channel::<String>();
    if let Some(mut out) = child.stdout.take() {
        thread::spawn(move || {
            let (mut kept, mut buf) = (Vec::new(), [0u8; 4096]);
            while let Ok(n) = out.read(&mut buf) {
                if n == 0 {
                    break;
                }
                let room = OUT_MAX.saturating_sub(kept.len());
                kept.extend_from_slice(&buf[..n.min(room)]);
            }
            let _ = tx.send(String::from_utf8_lossy(&kept).into_owned());
        });
    }
    let last: Arc<Mutex<String>> = Arc::new(Mutex::new(String::new()));
    if let Some(err) = child.stderr.take() {
        let l = Arc::clone(&last);
        thread::spawn(move || {
            for line in BufReader::new(err).lines().map_while(Result::ok) {
                if !line.trim().is_empty() {
                    *l.lock().unwrap() = line;
                }
            }
        });
    }
    let deadline = Instant::now() + wait;
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) if Instant::now() < deadline => thread::sleep(Duration::from_millis(20)),
            _ => {
                stop(child);
                return Err(TIMED_OUT.into());
            }
        }
    };
    let out = rx.recv_timeout(Duration::from_secs(1)).unwrap_or_default();
    thread::sleep(Duration::from_millis(50)); // the reader's last line
    let line = last.lock().unwrap().clone();
    Ok((status.code(), out, line))
}

/// Stop a hung `ssh` and its group, and wait for it.
fn stop(mut child: Child) {
    #[cfg(unix)]
    {
        let group = child.id() as libc::pid_t;
        // SAFETY: kill(2) on the group this module made for the child; no memory is touched
        unsafe { libc::kill(-group, libc::SIGKILL) };
    }
    let _ = child.kill();
    let _ = child.wait();
}

/// The check before the dialog offers Move: the file here ([`local`]), then the look and one read-only `ssh` with
/// [`check_script`] on computer `on` (a Remote machines id; not in remote-only mode). Writes nothing anywhere.
pub fn check(program: &OsStr, home: &Path, remote_active: bool, on: &str, root: &Path, id: &str, wait: Duration) -> Result<Checked, Refusal> {
    if on == "server" || remote_active {
        return Err(Refusal::new("not_peer", "a conversation moves only to a computer under Remote machines"));
    }
    let here = local(root, id)?;
    let (host, port) = crate::rterm::target(home, remote_active, on)?;
    let script = check_script(&here.cwd, id).ok_or("not a conversation omher can move")?;
    let (code, out, last) = run(program, &host, port, &script, None, wait)?;
    if let Some(why) = remote_refusal(code, &here.cwd, &last) {
        return Err(why);
    }
    let there = check_outcome(&out, here.version)?;
    Ok(Checked { cwd: here.cwd, bytes: here.bytes, here: shown(here.version), there: shown(there) })
}

/// [`run_ssh`]'s answer when `ssh` ran past its time.
const TIMED_OUT: &str = "that computer did not answer in time";

/// `r`, marked as a failure after the file began to stream: the copy may have landed there all the same.
pub fn may_be_there(mut r: Refusal) -> Refusal {
    r.why = format!("{}; the conversation may now be on that computer: look there before continuing it here, since continuing it in both places makes two separate conversations", r.why);
    r.maybe_there = true;
    r
}

/// What [`send`] did.
#[derive(Serialize, Debug, Clone, PartialEq)]
pub struct Sent {
    pub cwd: String,
    pub bytes: u64,
}

/// The longest folder a refusal names.
pub const FOLDER_SHOWN: usize = 200;

/// A folder as a refusal names it: at most [`FOLDER_SHOWN`] characters (then `…`), control characters made spaces. The
/// folder of a refusal can come from the conversation file itself, before it was found to be one omher can use.
pub fn shown_folder(f: &str) -> String {
    let clean: String = f.chars().map(|c| if c.is_control() { ' ' } else { c }).collect();
    if clean.chars().count() > FOLDER_SHOWN {
        format!("{}…", clean.chars().take(FOLDER_SHOWN).collect::<String>())
    } else {
        clean
    }
}

/// A blocking task's answer: its own result, or (it panicked or was cancelled) `other` with `stopped` as `stop` says.
pub fn joined<T>(got: Result<Result<T, Refusal>, String>, stop: &AtomicBool) -> Result<T, Refusal> {
    got.map_err(|e| {
        let mut r = Refusal::from(e);
        r.stopped = stop.load(Ordering::SeqCst);
        r
    })?
}

/// Holds [`MOVING`] for one move.
struct Moving;
impl Moving {
    fn take() -> Result<Self, Refusal> {
        MOVING.compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst).map(|_| Moving).map_err(|_| Refusal::new("busy", "another conversation is being moved; wait for it to finish"))
    }
}
impl Drop for Moving {
    fn drop(&mut self) {
        MOVING.store(false, Ordering::SeqCst);
    }
}

/// The move itself, after the person pressed Move and the row's program ended (`lib.rs` stops it first): the check
/// again (nothing changed there since the dialog), `not_open_here` (Claude Code's own list, run then: [`not_open`])
/// right before the file here is hashed, then the look and one `ssh` with [`copy_script`], the file on its stdin, and
/// `not_open_here` once more after the copy landed, whose refusal then says the conversation may be there now. One at
/// a time. Nothing here is changed or deleted, whatever happens.
pub fn send(program: &OsStr, home: &Path, remote_active: bool, on: &str, root: &Path, id: &str, wait: Duration, not_open_here: &dyn Fn() -> Result<(), Refusal>) -> Result<Sent, Refusal> {
    let _one = Moving::take()?;
    check(program, home, remote_active, on, root, id, CHECK_WAIT.min(wait))?;
    let here = local(root, id)?;
    let (host, port) = crate::rterm::target(home, remote_active, on)?;
    // the check there can take its 30 s: a `claude --resume` of this conversation started here meanwhile is caught
    // right before the file is read (refused, nothing sent) ...
    not_open_here()?;
    let (bytes, sha) = sha256_of(open_plain(&here.file)?)?;
    let script = copy_script(&here.cwd, id, bytes, &sha).ok_or("not a conversation omher can move")?;
    let file = open_plain(&here.file)?;
    let args = ssh_args(&host, port, &script).ok_or("not a host omher can use")?;
    let args = crate::rterm::looked(program, args, crate::rterm::LOOK_WAIT.min(wait))?;
    // from here the file streams: an answer that did not come back whole may hide a copy that landed (`ln` done, its
    // done line lost), so the person is told to look there before continuing it here
    let (code, out, last) = match run_ssh(program, &args, Some(file), wait) {
        Ok(got) => got,
        Err(e) if e == TIMED_OUT => return Err(may_be_there(Refusal::new("timeout", e))),
        Err(e) => return Err(e.into()),
    };
    // `ssh` failed or was ended, or the script there was ended by a signal (before `ln` its trap turns one into 98; after
    // `ln` the trap is cleared, so a signal there means the file may be in place)
    if matches!(code, Some(255) | None) || code.is_some_and(is_signal_exit) {
        return Err(may_be_there(remote_refusal(code, &here.cwd, &last).unwrap_or_else(|| Refusal::new("ssh", "ssh could not reach that computer"))));
    }
    if let Some(why) = remote_refusal(code, &here.cwd, &last) {
        return Err(why);
    }
    if !out.lines().any(|l| l.trim() == DONE_MARK) {
        return Err(may_be_there(Refusal::new("unconfirmed", "that computer did not confirm the copy")));
    }
    // ... and once more after the copy landed, before it counts as done: the file is there now, so it is named
    not_open_here().map_err(may_be_there)?;
    Ok(Sent { cwd: here.cwd, bytes })
}

/// rule 68's start for a moved conversation's row: the look with every word of [`start_args`], then that argv.
pub fn prepare(program: &OsStr, home: &Path, remote_active: bool, on: &str, link: &str, cwd: &str, id: &str, wait: Duration) -> Result<Vec<String>, String> {
    if !crate::rterm::valid_id(link) {
        return Err("not a session id omher made".into());
    }
    if on == "server" || remote_active {
        return Err("a conversation moves only to a computer under Remote machines".into());
    }
    let (host, port) = crate::rterm::target(home, remote_active, on)?;
    let args = start_args(&host, port, link, cwd, id).ok_or("not a conversation omher can continue there")?;
    crate::rterm::looked(program, args, wait)
}

// ---------------------------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const ID: &str = "0c649483-6cfb-4dc5-8299-a8c1a9ef4be0";
    const LINK: &str = "abcd2345wx";
    const SHA: &str = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";

    #[test]
    fn only_a_lowercase_uuid_is_a_conversation_id() {
        assert!(valid_conv_id(ID));
        for bad in ["", "0C649483-6CFB-4DC5-8299-A8C1A9EF4BE0", "0c649483-6cfb-4dc5-8299", "x'; rm -rf ~; '", "../../etc/passwd", "0c649483-6cfb-4dc5-8299-a8c1a9ef4be0\n"] {
            assert!(!valid_conv_id(bad), "{bad:?}");
        }
    }

    #[test]
    fn only_a_plain_absolute_posix_folder_is_taken() {
        for ok in ["/Users/demo/web-app", "/home/demo/my project", "/srv/a'b/c", "/Users/demo/프로젝트", "/opt/x$y"] {
            assert!(valid_folder(ok), "{ok}");
        }
        for bad in ["", "/", "relative/x", "C:\\Users\\demo\\web", "/Users/demo/", "/Users//demo", "/Users/./demo", "/Users/../etc", "/a\nb", "/a\\b", &format!("/{}", "a".repeat(FOLDER_MAX))] {
            assert!(!valid_folder(bad), "{bad:?}");
        }
    }

    #[test]
    fn the_project_folder_is_claude_codes_own_name_and_a_shortened_one_is_refused() {
        assert_eq!(project_dir("/Users/demo/web-app").as_deref(), Some("-Users-demo-web-app"));
        assert_eq!(project_dir("/home/demo/my.project").as_deref(), Some("-home-demo-my-project"));
        // over 200 characters Claude Code shortens it with a hash omher does not make
        let long = format!("/{}", "a".repeat(SLUG_MAX));
        assert_eq!(project_dir(&long), None);
        assert!(project_dir(&format!("/{}", "a".repeat(SLUG_MAX - 1))).is_some());
        assert_eq!(project_dir("C:\\Users\\demo"), None);
    }

    #[test]
    fn the_check_is_one_constant_script_with_only_the_folder_and_id_put_in() {
        let s = check_script("/Users/demo/web-app", ID).unwrap();
        assert_eq!(
            s,
            "PATH=\"$PATH:$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin\"; \
command -v tmux >/dev/null 2>&1 || exit 97; command -v claude >/dev/null 2>&1 || exit 90; \
[ -z \"${CLAUDE_CONFIG_DIR-}\" ] && [ -z \"${CLAUDE_CODE_PROJECT_DIR_NAME-}\" ] || exit 91; \
p=\"$HOME/.claude/projects\"; [ -d \"$p\" ] || exit 92; { [ ! -L \"$p\" ] && [ -O \"$p\" ]; } || exit 89; \
s=\"$p/-Users-demo-web-app\"; if [ -e \"$s\" ] || [ -L \"$s\" ]; then { [ -d \"$s\" ] && [ ! -L \"$s\" ] && [ -O \"$s\" ]; } || exit 89; fi; \
d='/Users/demo/web-app'; [ -d \"$d\" ] && [ \"$(cd -- \"$d\" 2>/dev/null && pwd -P)\" = \"$d\" ] || exit 93; \
f=\"$s/0c649483-6cfb-4dc5-8299-a8c1a9ef4be0.jsonl\"; if [ -e \"$f\" ] || [ -L \"$f\" ]; then exit 94; fi; \
{ command -v sha256sum || command -v shasum; } >/dev/null 2>&1 || exit 96; v=$(claude --version 2>/dev/null) || exit 95; printf 'omher-move-check %s\\n' \"$v\""
        );
        // a folder with a quote is quoted, never spliced
        assert!(check_script("/srv/a'b", ID).unwrap().contains("d='/srv/a'\"'\"'b';"));
        assert_eq!(check_script("/Users/demo", "nope"), None);
        assert_eq!(check_script("C:\\x", ID), None);
        // it writes nothing: no redirection into a file, no mkdir, cat, ln, rm or mv
        for w in ["mkdir", " cat ", "ln ", "rm ", "mv ", "> \"", ">\""] {
            assert!(!s.contains(w), "{w}");
        }
    }

    #[test]
    fn the_copy_writes_one_file_through_a_temporary_name_and_never_overwrites() {
        let s = copy_script("/Users/demo/web-app", ID, 1234, SHA).unwrap();
        assert_eq!(
            s,
            "PATH=\"$PATH:$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin\"; umask 077; \
[ -z \"${CLAUDE_CONFIG_DIR-}\" ] && [ -z \"${CLAUDE_CODE_PROJECT_DIR_NAME-}\" ] || exit 91; \
p=\"$HOME/.claude/projects\"; [ -d \"$p\" ] || exit 92; { [ ! -L \"$p\" ] && [ -O \"$p\" ]; } || exit 89; \
s=\"$p/-Users-demo-web-app\"; f=\"$s/0c649483-6cfb-4dc5-8299-a8c1a9ef4be0.jsonl\"; t=\"$s/.0c649483-6cfb-4dc5-8299-a8c1a9ef4be0.jsonl.omher-part\"; m=; \
if [ -e \"$f\" ] || [ -L \"$f\" ]; then exit 94; fi; \
if [ -e \"$s\" ] || [ -L \"$s\" ]; then { [ -d \"$s\" ] && [ ! -L \"$s\" ] && [ -O \"$s\" ]; } || exit 89; else mkdir -- \"$s\" || exit 98; m=1; fi; \
fail() { rm -f -- \"$t\"; if [ -n \"$m\" ]; then rmdir -- \"$s\" 2>/dev/null; fi; exit \"$1\"; }; \
trap 'fail 98' HUP INT TERM PIPE; rm -f -- \"$t\"; ( set -C; cat > \"$t\" ) || fail 98; \
n=$(wc -c < \"$t\" | tr -d ' '); h=$( { sha256sum < \"$t\" 2>/dev/null || shasum -a 256 < \"$t\" 2>/dev/null; } | cut -c1-64); \
if [ \"$n\" != 1234 ] || [ \"$h\" != 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08 ]; then fail 99; fi; \
ln -- \"$t\" \"$f\" 2>/dev/null || { if [ -e \"$f\" ]; then fail 94; fi; fail 98; }; \
trap - HUP INT TERM PIPE; rm -f -- \"$t\"; echo omher-move-done"
        );
        // the folder is not in it at all (only its project name); bad inputs give no script
        assert!(!s.contains("/Users/demo/web-app"));
        assert_eq!(copy_script("/Users/demo/web-app", ID, 0, SHA), None);
        assert_eq!(copy_script("/Users/demo/web-app", ID, MAX_BYTES + 1, SHA), None);
        assert_eq!(copy_script("/Users/demo/web-app", ID, 10, "abc"), None);
        assert_eq!(copy_script("/Users/demo/web-app", ID, 10, &SHA.to_uppercase()), None);
        assert_eq!(copy_script("/Users/demo/web-app", "nope", 10, SHA), None);
    }

    #[test]
    fn the_start_is_rule_68s_script_whose_tmux_runs_claudes_own_resume() {
        let inner = resume_inner("/srv/a'b c", ID).unwrap();
        assert_eq!(
            inner,
            "PATH=\"$PATH:$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin\"; unset CLAUDE_CONFIG_DIR CLAUDE_CODE_PROJECT_DIR_NAME; \
cd -- '/srv/a'\"'\"'b c' || exit 1; claude --resume 0c649483-6cfb-4dc5-8299-a8c1a9ef4be0; exec \"${SHELL:-/bin/sh}\" -l"
        );
        let cmd = start_command(LINK, "/Users/demo/web-app", ID).unwrap();
        let want_tmux = format!("exec tmux new-session -A -s omher-{LINK} {}", sh_quote(&format!("sh -c {}", sh_quote(&resume_inner("/Users/demo/web-app", ID).unwrap()))));
        assert_eq!(cmd, format!("sh -c {}", sh_quote(&crate::rterm::script(LINK, &want_tmux).unwrap())));
        assert!(cmd.starts_with("sh -c 'PATH=\"$PATH:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin\"; command -v tmux >/dev/null 2>&1 || exit 97; exec tmux new-session -A -s omher-abcd2345wx "));
        assert_eq!(start_command("nope", "/Users/demo", ID), None);
        assert_eq!(start_command(LINK, "/Users/demo", "nope"), None);
        assert_eq!(start_command(LINK, "relative", ID), None);
        let a = start_args("demo@mini", Some(2222), LINK, "/Users/demo/web-app", ID).unwrap();
        let plain = crate::rterm::start_args("demo@mini", Some(2222), LINK).unwrap();
        // the same argv as rule 68's row, the remote command aside
        assert_eq!(a[..a.len() - 1], plain[..plain.len() - 1]);
        assert_eq!(a.last().unwrap(), &cmd);
        assert_eq!(start_args("-oProxyCommand=x", None, LINK, "/Users/demo", ID), None);
    }

    #[test]
    fn the_check_and_copy_argv_is_fixed_apart_from_host_port_and_script() {
        let a = ssh_args("demo@mini", None, "true").unwrap();
        let plain = crate::rterm::end_args("demo@mini", None, LINK).unwrap();
        // rule 68's end argv: the same options, -T -x -a, the host, then one remote command word
        assert_eq!(a[..a.len() - 1], plain[..plain.len() - 1]);
        assert_eq!(a.last().unwrap(), "sh -c 'true'");
        for w in ["-L", "-R", "-D", "-f", "-N", "-n", "-W", "-A", "-X", "-Y", "-M", "-t"] {
            assert!(!a.iter().any(|x| x == w), "{w}");
        }
        assert_eq!(ssh_args("mini;reboot", None, "true"), None);
        assert_eq!(ssh_args("mini", Some(0), "true"), None);
    }

    #[test]
    fn versions_compare_as_numbers_and_an_older_cli_there_refuses() {
        assert_eq!(parse_version("2.1.332 (Claude Code)"), Some((2, 1, 332)));
        assert_eq!(parse_version("2.1.9"), Some((2, 1, 9)));
        assert_eq!(parse_version("2.1.9-beta.1"), Some((2, 1, 9)));
        assert_eq!(parse_version("Claude Code"), None);
        assert_eq!(parse_version(""), None);
        assert_eq!(check_outcome("omher-move-check 2.1.332 (Claude Code)\n", (2, 1, 332)), Ok((2, 1, 332)));
        assert_eq!(check_outcome("motd line\nomher-move-check 2.2.0 (Claude Code)\n", (2, 1, 332)), Ok((2, 2, 0)));
        assert_eq!(check_outcome("omher-move-check 2.1.40 (Claude Code)\n", (2, 1, 332)).unwrap_err(), "Claude Code on that computer is 2.1.40, older than the 2.1.332 that wrote this conversation; update it there first");
        assert!(check_outcome("", (2, 1, 0)).is_err());
        assert!(check_outcome("omher-move-check nonsense\n", (2, 1, 0)).is_err());
    }

    #[test]
    fn every_remote_exit_says_why_in_one_line() {
        assert_eq!(remote_refusal(Some(0), "/w", ""), None);
        for (code, starts) in [
            (97, "tmux is not on that computer"),
            (90, "Claude Code is not on that computer"),
            (91, "CLAUDE_CONFIG_DIR or CLAUDE_CODE_PROJECT_DIR_NAME is set"),
            (89, "~/.claude/projects, or this project's folder in it, on that computer is a link or not a folder of your own"),
            (92, "Claude Code has not run on that computer yet"),
            (93, "/w is not a folder on that computer at that same path"),
            (94, "that computer already has a file of this conversation"),
            (95, "Claude Code on that computer did not say its version"),
            (96, "that computer has neither sha256sum nor shasum"),
            (98, "the conversation could not be written on that computer"),
            (99, "the copy on that computer did not match this file"),
        ] {
            assert!(remote_refusal(Some(code), "/w", "").unwrap().starts_with(starts), "{code}");
        }
        assert_eq!(remote_refusal(Some(255), "/w", "demo@mini: Permission denied (publickey).").as_deref(), Some("demo@mini: Permission denied (publickey)."));
        assert_eq!(remote_refusal(None, "/w", "").as_deref(), Some("ssh could not reach that computer"));
    }

    // ---- this computer's file -----------------------------------------------------------------

    fn temp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("omher-cmove-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn transcript(cwd: &str, version: &str, lines: usize) -> String {
        let mut t = String::new();
        for i in 0..lines {
            t.push_str(&serde_json::json!({"type": "user", "cwd": cwd, "version": version, "sessionId": ID, "n": i}).to_string());
            t.push('\n');
        }
        t
    }

    fn put(root: &Path, dir: &str, id: &str, text: &str) -> PathBuf {
        let d = root.join("projects").join(dir);
        std::fs::create_dir_all(&d).unwrap();
        let p = d.join(format!("{id}.jsonl"));
        std::fs::write(&p, text).unwrap();
        p
    }

    #[test]
    fn the_file_here_is_found_and_read_only_as_claude_code_keeps_it() {
        let root = temp("local");
        let t = transcript("/Users/demo/web-app", "2.1.332", 3);
        put(&root, "-Users-demo-web-app", ID, &t);
        let l = local(&root, ID).unwrap();
        assert_eq!(l.cwd, "/Users/demo/web-app");
        assert_eq!(l.bytes, t.len() as u64);
        assert_eq!(l.version, (2, 1, 332));
        assert_eq!(local(&root, "nope").unwrap_err(), "not a Claude Code conversation id");
        assert_eq!(local(&root, "11111111-2222-3333-4444-555555555555").unwrap_err(), "this conversation's file is not on this computer");
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_file_here_that_could_not_arrive_the_same_way_is_refused() {
        // a Windows folder
        let root = temp("win");
        put(&root, "C--Users-demo-web", ID, &transcript("C:\\Users\\demo\\web", "2.1.332", 1));
        assert!(local(&root, ID).unwrap_err().contains("is not a folder path a Mac or Linux computer can have"));
        let _ = std::fs::remove_dir_all(&root);
        // kept under another name than the folder's own (CLAUDE_CODE_PROJECT_DIR_NAME, or a shortened name)
        let root = temp("named");
        put(&root, "work", ID, &transcript("/Users/demo/web-app", "2.1.332", 1));
        assert!(local(&root, ID).unwrap_err().contains("under a project name"));
        let _ = std::fs::remove_dir_all(&root);
        // no version
        let root = temp("nover");
        put(&root, "-Users-demo-web-app", ID, &format!("{}\n", serde_json::json!({"cwd": "/Users/demo/web-app"})));
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation does not say which Claude Code version wrote it");
        let _ = std::fs::remove_dir_all(&root);
        // no folder
        let root = temp("nocwd");
        put(&root, "-Users-demo-web-app", ID, &format!("{}\n", serde_json::json!({"version": "2.1.332"})));
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation does not name the folder it ran in");
        let _ = std::fs::remove_dir_all(&root);
        // empty, and two copies
        let root = temp("two");
        put(&root, "-Users-demo-web-app", ID, "");
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation's file is empty");
        put(&root, "-Users-demo-other", ID, &transcript("/Users/demo/other", "2.1.332", 1));
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation has more than one file on this computer");
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn a_file_over_the_cap_is_refused_before_anything_is_read() {
        let root = temp("big");
        let p = put(&root, "-Users-demo-web-app", ID, &transcript("/Users/demo/web-app", "2.1.332", 1));
        // a sparse file past the cap: nothing of it is read
        File::options().write(true).open(&p).unwrap().set_len(MAX_BYTES + 1).unwrap();
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation's file is 512 MB; omher moves one of at most 512 MB");
        let _ = std::fs::remove_dir_all(root);
    }

    #[cfg(unix)]
    #[test]
    fn a_linked_file_is_refused() {
        let root = temp("link");
        let away = temp("link-away");
        let real = away.join(format!("{ID}.jsonl"));
        std::fs::write(&real, transcript("/Users/demo/web-app", "2.1.332", 1)).unwrap();
        std::fs::create_dir_all(root.join("projects/-Users-demo-web-app")).unwrap();
        std::os::unix::fs::symlink(&real, root.join("projects/-Users-demo-web-app").join(format!("{ID}.jsonl"))).unwrap();
        assert!(local(&root, ID).unwrap_err().contains("is a link or outside"));
        let _ = std::fs::remove_dir_all(root);
        let _ = std::fs::remove_dir_all(away);
    }

    // ---- against a stand-in `ssh` that runs the remote script here ----------------------------

    /// A stand-in for `ssh`. As `ssh -G` it writes its argv and prints a clean config (or a forward for host `*@lf`).
    /// Otherwise it writes its argv, then runs the remote command word with `/bin/sh -c`, in a home of the test's own
    /// (`$0`'s folder `/home`), with a `PATH` holding stand-ins for `claude` and `tmux` and this computer's tools, so the
    /// scripts above really run, file and all; host `*@down` fails as `ssh` does instead.
    #[cfg(unix)]
    const FAKE: &str = r#"#!/bin/sh
[ "$1" = --first-run ] && exit 0
host=""; prev=""; for a in "$@"; do [ "$prev" = "--" ] && host="$a"; prev="$a"; done
dir=$(dirname "$0")
if [ "$1" = "-G" ]; then
  { for a in "$@"; do echo "$a"; done; } > "$0.$$.g"
  echo "host $host"; echo "sessiontype default"; echo "stdinnull no"; echo "forkafterauthentication no"
  case "$host" in *@lf) echo "localforward 9001 [10.0.0.5]:22";; esac
  exit 0
fi
{ for a in "$@"; do echo "$a"; done; } > "$0.$$.run"
case "$host" in *@down) echo "ssh: connect to host down port 22: Connection refused" >&2; exit 255;; esac
for a in "$@"; do last="$a"; done
lost=""; case "$host" in *@lost) case "$last" in *omher-move-done*) lost=1;; esac;; esac
# this computer's own tools in the fixed folders (a Homebrew tmux) must not stand in for the "remote" ones
last=$(printf '%s' "$last" | sed 's#:/usr/local/bin:/opt/homebrew/bin:/opt/local/bin:/home/linuxbrew/.linuxbrew/bin##')
cd "$dir/home" || exit 250
# the login shell there (`$dir/login` names one; else /bin/sh), as sshd runs the remote command through it
login=/bin/sh; [ -f "$dir/login" ] && login=$(cat "$dir/login")
if [ -n "$lost" ]; then
  # the copy runs there, but its answer never comes back (a cut connection after `ln`)
  HOME="$dir/home" PATH="$dir/bin:/usr/bin:/bin" /bin/sh -c "$last" >/dev/null 2>&1
  echo "client_loop: send disconnect: Broken pipe" >&2; exit 255
fi
HOME="$dir/home" PATH="$dir/bin:/usr/bin:/bin" exec "$login" -c "$last"
"#;

    /// The tests that move hold this, since a move holds [`MOVING`] for the whole process.
    #[cfg(unix)]
    static SERIAL: Mutex<()> = Mutex::new(());
    #[cfg(unix)]
    fn serial() -> std::sync::MutexGuard<'static, ()> {
        SERIAL.lock().unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    #[cfg(unix)]
    struct Rig {
        dir: PathBuf,
        prog: PathBuf,
        home: PathBuf,
        there: PathBuf,
        root: PathBuf,
    }

    /// A stand-in `ssh`, a "remote" home with `.claude/projects` and a working folder at the same path as the
    /// conversation's, stand-in `claude` (printing `version`) and `tmux`, and a Claude home here holding the
    /// conversation, whose folder is the working folder's real path (so `pwd -P` agrees on macOS's `/private/var`).
    #[cfg(unix)]
    fn rig(name: &str, version: &str) -> Rig {
        use std::os::unix::fs::PermissionsExt;
        let dir = temp(name).canonicalize().unwrap();
        let prog = dir.join("ssh");
        std::fs::write(&prog, FAKE).unwrap();
        std::fs::set_permissions(&prog, std::fs::Permissions::from_mode(0o755)).unwrap();
        let bin = dir.join("bin");
        std::fs::create_dir_all(&bin).unwrap();
        for (n, body) in [("claude", format!("#!/bin/sh\necho '{version} (Claude Code)'\n")), ("tmux", "#!/bin/sh\nexit 0\n".to_string())] {
            std::fs::write(bin.join(n), body).unwrap();
            std::fs::set_permissions(bin.join(n), std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        let there = dir.join("home");
        std::fs::create_dir_all(there.join(".claude/projects")).unwrap();
        let work = dir.join("work");
        std::fs::create_dir_all(&work).unwrap();
        let home = dir.join("omher-home");
        std::fs::create_dir_all(&home).unwrap();
        crate::peers::write_peers(
            &home,
            &[
                crate::peers::Peer { id: "mini".into(), label: "Mac mini".into(), host: "demo@mini".into(), port: None, mode: crate::peers::PeerMode::Hermes, bootstrap: crate::peers::Bootstrap::Posix },
                crate::peers::Peer { id: "down".into(), label: "down".into(), host: "demo@down".into(), port: None, mode: crate::peers::PeerMode::Hermes, bootstrap: crate::peers::Bootstrap::Posix },
                crate::peers::Peer { id: "lf".into(), label: "lf".into(), host: "demo@lf".into(), port: None, mode: crate::peers::PeerMode::Hermes, bootstrap: crate::peers::Bootstrap::Posix },
                crate::peers::Peer { id: "lost".into(), label: "lost".into(), host: "demo@lost".into(), port: None, mode: crate::peers::PeerMode::Hermes, bootstrap: crate::peers::Bootstrap::Posix },
            ],
        )
        .unwrap();
        let root = dir.join("claude-here");
        let cwd = work.to_string_lossy().into_owned();
        put(&root, &crate::past_chats::claude_slug(&cwd), ID, &transcript(&cwd, "2.1.332", 50));
        // macOS checks a program the first time it runs, which takes seconds while many wait for it. The app gives
        // `ssh -G` five, and the person's own ssh was checked long ago: so is this one, before anything times it.
        assert!(Command::new(&prog).arg("--first-run").status().unwrap().success());
        Rig { dir, prog, home, there, root }
    }

    #[cfg(unix)]
    impl Rig {
        fn cwd(&self) -> String {
            self.dir.join("work").to_string_lossy().into_owned()
        }
        fn arrived(&self) -> PathBuf {
            self.there.join(".claude/projects").join(crate::past_chats::claude_slug(&self.cwd())).join(format!("{ID}.jsonl"))
        }
        fn here(&self) -> PathBuf {
            self.root.join("projects").join(crate::past_chats::claude_slug(&self.cwd())).join(format!("{ID}.jsonl"))
        }
        fn runs(&self, ext: &str) -> usize {
            std::fs::read_dir(&self.dir).unwrap().flatten().filter(|e| e.path().extension().is_some_and(|x| x == ext)).count()
        }
        /// Every file under the "remote" home, relative.
        fn files_there(&self) -> Vec<String> {
            fn walk(base: &Path, d: &Path, out: &mut Vec<String>) {
                for e in std::fs::read_dir(d).unwrap().flatten() {
                    let p = e.path();
                    if p.is_dir() {
                        walk(base, &p, out);
                    } else {
                        out.push(p.strip_prefix(base).unwrap().to_string_lossy().into_owned());
                    }
                }
            }
            let mut out = Vec::new();
            walk(&self.there, &self.there, &mut out);
            out.sort();
            out
        }
    }

    #[cfg(unix)]
    #[test]
    fn the_check_passes_and_writes_nothing_there() {
        let r = rig("check", "2.1.400");
        let c = check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap();
        assert_eq!(c, Checked { cwd: r.cwd(), bytes: std::fs::metadata(r.here()).unwrap().len(), here: "2.1.332".into(), there: "2.1.400".into() });
        assert!(r.files_there().is_empty(), "{:?}", r.files_there());
        // the look ran with every word of the ssh that followed: this stand-in knows the later options, so a second
        // look runs with them added, as rule 68's start does
        assert_eq!(r.runs("g"), 2);
        assert_eq!(r.runs("run"), 1);
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[cfg(unix)]
    #[test]
    fn the_checks_that_refuse() {
        // an older Claude Code there
        let r = rig("older", "2.1.40");
        assert!(check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err().contains("older than the 2.1.332"));
        let _ = std::fs::remove_dir_all(&r.dir);
        // a file of this conversation already there
        let r = rig("exists", "2.1.332");
        std::fs::create_dir_all(r.arrived().parent().unwrap()).unwrap();
        std::fs::write(r.arrived(), "theirs\n").unwrap();
        assert!(check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err().starts_with("that computer already has a file of this conversation"));
        assert_eq!(std::fs::read_to_string(r.arrived()).unwrap(), "theirs\n");
        let _ = std::fs::remove_dir_all(&r.dir);
        // the folder is not there at that path
        let r = rig("nofolder", "2.1.332");
        std::fs::remove_dir_all(r.dir.join("work")).unwrap();
        assert!(check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err().contains("is not a folder on that computer at that same path"));
        let _ = std::fs::remove_dir_all(&r.dir);
        // the folder there is reached through a link (Claude Code would key it by the real one)
        let r = rig("linkfolder", "2.1.332");
        std::fs::rename(r.dir.join("work"), r.dir.join("real-work")).unwrap();
        std::os::unix::fs::symlink(r.dir.join("real-work"), r.dir.join("work")).unwrap();
        assert!(check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err().contains("same path"));
        let _ = std::fs::remove_dir_all(&r.dir);
        // Claude Code never ran there, or no claude, or no tmux
        let r = rig("noprojects", "2.1.332");
        std::fs::remove_dir_all(r.there.join(".claude")).unwrap();
        assert!(check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err().starts_with("Claude Code has not run on that computer yet"));
        std::fs::remove_file(r.dir.join("bin/claude")).unwrap();
        assert!(check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err().starts_with("Claude Code is not on that computer"));
        let _ = std::fs::remove_dir_all(&r.dir);
        // ssh fails, a config forward refuses before any ssh, and remote-only mode or the server is refused
        let r = rig("refusals", "2.1.332");
        assert_eq!(check(r.prog.as_os_str(), &r.home, false, "down", &r.root, ID, CHECK_WAIT).unwrap_err(), "ssh: connect to host down port 22: Connection refused");
        let before = r.runs("run");
        assert!(check(r.prog.as_os_str(), &r.home, false, "lf", &r.root, ID, CHECK_WAIT).unwrap_err().contains("LocalForward"));
        assert_eq!(r.runs("run"), before);
        assert!(check(r.prog.as_os_str(), &r.home, true, "mini", &r.root, ID, CHECK_WAIT).is_err());
        assert!(check(r.prog.as_os_str(), &r.home, false, "server", &r.root, ID, CHECK_WAIT).is_err());
        assert!(check(r.prog.as_os_str(), &r.home, false, "nobody", &r.root, ID, CHECK_WAIT).is_err());
        assert_eq!(r.runs("run"), before);
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[cfg(unix)]
    #[test]
    fn the_copy_arrives_whole_owner_only_and_checked_and_nothing_else_is_written() {
        let _serial = serial();
        use std::os::unix::fs::PermissionsExt;
        let r = rig("copy", "2.1.332");
        let before = std::fs::read(r.here()).unwrap();
        let sent = send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &|| Ok(())).unwrap();
        assert_eq!(sent, Sent { cwd: r.cwd(), bytes: before.len() as u64 });
        assert_eq!(std::fs::read(r.arrived()).unwrap(), before);
        assert_eq!(std::fs::metadata(r.arrived()).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(std::fs::metadata(r.arrived().parent().unwrap()).unwrap().permissions().mode() & 0o777, 0o700);
        // exactly one file there, no temporary left; the file here unchanged
        let slug = crate::past_chats::claude_slug(&r.cwd());
        assert_eq!(r.files_there(), vec![format!(".claude/projects/{slug}/{ID}.jsonl")]);
        assert_eq!(std::fs::read(r.here()).unwrap(), before);
        // a second move finds it there and overwrites nothing
        assert!(send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &|| Ok(())).unwrap_err().starts_with("that computer already has a file of this conversation"));
        assert_eq!(std::fs::read(r.arrived()).unwrap(), before);
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[cfg(unix)]
    #[test]
    fn a_copy_that_arrives_wrong_is_removed_there_and_nothing_here_changes() {
        let _serial = serial();
        // the hash checked there is the one made here: a script given another hash keeps nothing
        let r = rig("wrong", "2.1.332");
        let script = copy_script(&r.cwd(), ID, std::fs::metadata(r.here()).unwrap().len(), SHA).unwrap();
        let (code, _, _) = run(r.prog.as_os_str(), "demo@mini", None, &script, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
        assert_eq!(code, Some(ARRIVED_WRONG));
        assert!(r.files_there().is_empty(), "{:?}", r.files_there());
        // a size that does not match keeps nothing either
        let (sz, sha) = sha256_of(open_plain(&r.here()).unwrap()).unwrap();
        let script = copy_script(&r.cwd(), ID, sz + 1, &sha).unwrap();
        let (code, _, _) = run(r.prog.as_os_str(), "demo@mini", None, &script, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
        assert_eq!(code, Some(ARRIVED_WRONG));
        assert!(r.files_there().is_empty(), "{:?}", r.files_there());
        // a file that appeared there after the check (a race) is not overwritten: ln refuses it
        let script = copy_script(&r.cwd(), ID, sz, &sha).unwrap();
        let racy = script.replacen("if [ -e \"$f\" ] || [ -L \"$f\" ]; then exit 94; fi;", "", 1).replacen("( set -C;", "echo theirs > \"$f\"; ( set -C;", 1);
        let (code, _, _) = run(r.prog.as_os_str(), "demo@mini", None, &racy, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
        assert_eq!(code, Some(ALREADY_THERE));
        assert_eq!(std::fs::read_to_string(r.arrived()).unwrap(), "theirs\n");
        assert_eq!(r.files_there().len(), 1, "{:?}", r.files_there());
        // a failed ssh: nothing here changed
        let before = std::fs::read(r.here()).unwrap();
        std::fs::remove_file(r.arrived()).unwrap();
        assert!(send(r.prog.as_os_str(), &r.home, false, "down", &r.root, ID, COPY_WAIT, &|| Ok(())).is_err());
        assert_eq!(std::fs::read(r.here()).unwrap(), before);
        assert!(!r.arrived().exists());
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[cfg(unix)]
    #[test]
    fn one_move_at_a_time() {
        let _serial = serial();
        let r = rig("one", "2.1.332");
        let held = Moving::take().unwrap();
        assert_eq!(send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &|| Ok(())).unwrap_err(), "another conversation is being moved; wait for it to finish");
        assert!(r.files_there().is_empty());
        drop(held);
        assert!(send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &|| Ok(())).is_ok());
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[cfg(unix)]
    #[test]
    fn the_rows_start_runs_the_look_with_every_word_and_its_tmux_command_resumes_here() {
        let r = rig("start", "2.1.332");
        let args = prepare(r.prog.as_os_str(), &r.home, false, "mini", LINK, &r.cwd(), ID, crate::rterm::LOOK_WAIT).unwrap();
        assert_eq!(args, crate::rterm::with_later(&start_args("demo@mini", None, LINK, &r.cwd(), ID).unwrap()));
        assert_eq!(r.runs("g"), 2);
        assert_eq!(r.runs("run"), 0);
        assert!(prepare(r.prog.as_os_str(), &r.home, false, "lf", LINK, &r.cwd(), ID, crate::rterm::LOOK_WAIT).unwrap_err().contains("LocalForward"));
        assert!(prepare(r.prog.as_os_str(), &r.home, false, "mini", LINK, "relative", ID, crate::rterm::LOOK_WAIT).is_err());
        assert!(prepare(r.prog.as_os_str(), &r.home, false, "mini", "nope", &r.cwd(), ID, crate::rterm::LOOK_WAIT).is_err());
        assert!(prepare(r.prog.as_os_str(), &r.home, true, "server", LINK, &r.cwd(), ID, crate::rterm::LOOK_WAIT).is_err());
        // what tmux would run there, run here with a stand-in claude that writes its argv and folder: it starts in the
        // folder with --resume and the id, without CLAUDE_CONFIG_DIR, then the login shell (a stand-in that exits)
        use std::os::unix::fs::PermissionsExt;
        let log = r.dir.join("claude.log");
        std::fs::write(r.dir.join("bin/claude"), format!("#!/bin/sh\n{{ pwd -P; echo \"$@\"; echo \"cfg=${{CLAUDE_CONFIG_DIR-unset}}\"; }} > '{}'\n", log.display())).unwrap();
        std::fs::set_permissions(r.dir.join("bin/claude"), std::fs::Permissions::from_mode(0o755)).unwrap();
        let st = Command::new("/bin/sh")
            .arg("-c")
            .arg(resume_inner(&r.cwd(), ID).unwrap())
            .env("HOME", &r.there)
            .env("PATH", format!("{}:/usr/bin:/bin", r.dir.join("bin").display()))
            .env("CLAUDE_CONFIG_DIR", "/elsewhere")
            .env("SHELL", "/usr/bin/true")
            .status()
            .unwrap();
        assert!(st.success());
        assert_eq!(std::fs::read_to_string(&log).unwrap(), format!("{}\n--resume {ID}\ncfg=unset\n", r.cwd()));
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    // ---- review fixes (security review of rule 70) ----------------------------------------------

    #[test]
    fn a_folder_with_a_bang_is_refused_with_why() {
        // csh and tcsh read `!` as history even inside single quotes (S5)
        assert!(!valid_folder("/Users/demo/a!b"));
        let root = temp("bang");
        put(&root, &crate::past_chats::claude_slug("/Users/demo/a!b"), ID, &transcript("/Users/demo/a!b", "2.1.332", 1));
        assert!(local(&root, ID).unwrap_err().contains("csh"), "{:?}", local(&root, ID));
        let _ = std::fs::remove_dir_all(root);
    }

    #[cfg(unix)]
    #[test]
    fn a_linked_project_folder_or_projects_folder_here_is_refused() {
        // rule 30 refuses a link anywhere under the CLI's folders; so does the move (M2), even a link that stays inside
        // the Claude home
        let root = temp("linkdir");
        let inner = root.join("elsewhere");
        std::fs::create_dir_all(&inner).unwrap();
        std::fs::write(inner.join(format!("{ID}.jsonl")), transcript("/Users/demo/web-app", "2.1.332", 1)).unwrap();
        std::fs::create_dir_all(root.join("projects")).unwrap();
        std::os::unix::fs::symlink(&inner, root.join("projects/-Users-demo-web-app")).unwrap();
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation's folder is a link; omher moves only a conversation kept in Claude Code's own folders");
        let _ = std::fs::remove_dir_all(&root);
        // the projects folder itself a link, inside the home
        let root = temp("linkprojects");
        put(&root.join("real"), "-Users-demo-web-app", ID, &transcript("/Users/demo/web-app", "2.1.332", 1));
        std::os::unix::fs::symlink(root.join("real/projects"), root.join("projects")).unwrap();
        assert_eq!(local(&root, ID).unwrap_err(), "this conversation's folder is a link; omher moves only a conversation kept in Claude Code's own folders");
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn the_row_there_and_the_check_leave_out_the_project_name_variable() {
        // S4: an existing tmux server's environment there can carry it
        assert!(resume_inner("/Users/demo/web-app", ID).unwrap().contains("unset CLAUDE_CONFIG_DIR CLAUDE_CODE_PROJECT_DIR_NAME;"));
        let check = check_script("/Users/demo/web-app", ID).unwrap();
        assert!(check.contains("[ -z \"${CLAUDE_CODE_PROJECT_DIR_NAME-}\" ]"), "{check}");
        assert!(copy_script("/Users/demo/web-app", ID, 10, SHA).unwrap().contains("[ -z \"${CLAUDE_CODE_PROJECT_DIR_NAME-}\" ]"));
    }

    #[cfg(unix)]
    #[test]
    fn the_copy_writes_only_into_folders_of_the_persons_own_and_leaves_no_empty_folder() {
        let _serial = serial();
        // S2: a project folder there that is a link: refused by the check and by the copy, nothing written through it
        let r = rig("linkthere", "2.1.332");
        let slug = crate::past_chats::claude_slug(&r.cwd());
        let elsewhere = r.dir.join("elsewhere");
        std::fs::create_dir_all(&elsewhere).unwrap();
        std::os::unix::fs::symlink(&elsewhere, r.there.join(".claude/projects").join(&slug)).unwrap();
        let why = check(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, CHECK_WAIT).unwrap_err();
        assert!(why.contains("not a folder of your own"), "{why}");
        let (sz, sha) = sha256_of(open_plain(&r.here()).unwrap()).unwrap();
        let script = copy_script(&r.cwd(), ID, sz, &sha).unwrap();
        let (code, _, _) = run(r.prog.as_os_str(), "demo@mini", None, &script, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
        assert_eq!(code, Some(NOT_YOURS));
        assert_eq!(std::fs::read_dir(&elsewhere).unwrap().count(), 0);
        let _ = std::fs::remove_dir_all(&r.dir);
        // a copy that arrives wrong removes the project folder it made (and only one it made)
        let r = rig("rmdir", "2.1.332");
        let script = copy_script(&r.cwd(), ID, sz + 1, &sha).unwrap();
        let (code, _, _) = run(r.prog.as_os_str(), "demo@mini", None, &script, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
        assert_eq!(code, Some(ARRIVED_WRONG));
        assert!(!r.there.join(".claude/projects").join(&slug).exists());
        // a folder that was there before stays
        std::fs::create_dir_all(r.there.join(".claude/projects").join(&slug)).unwrap();
        let (code, _, _) = run(r.prog.as_os_str(), "demo@mini", None, &script, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
        assert_eq!(code, Some(ARRIVED_WRONG));
        assert!(r.there.join(".claude/projects").join(&slug).is_dir());
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[cfg(unix)]
    #[test]
    fn a_copy_whose_answer_was_lost_says_it_may_be_there_now() {
        let _serial = serial();
        // S1: the file landed, the connection dropped before its done line: the person is told to look there
        let r = rig("lost", "2.1.332");
        let why = send(r.prog.as_os_str(), &r.home, false, "lost", &r.root, ID, COPY_WAIT, &|| Ok(())).unwrap_err();
        assert!(why.contains("may now be on that computer"), "{why}");
        assert!(why.contains("two separate conversations"), "{why}");
        assert!(r.arrived().exists());
        assert!(why.maybe_there && why.code == "ssh", "{why:?}");
        // a refusal that kept nothing there says nothing of the kind
        let why = send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &|| Ok(())).unwrap_err();
        assert!(!why.contains("may now be on that computer"), "{why}");
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    fn listed(id: &str, pid: Option<u32>) -> crate::agent_state::Listed {
        crate::agent_state::Listed { session_id: id.into(), pid, status: "idle", waiting_for: None }
    }

    #[test]
    fn the_shell_ties_the_move_to_the_rows_own_conversation_and_every_cannot_tell_refuses() {
        // M1: the conversation this shell started the row with, and Claude Code's own list, run now
        const OTHER: &str = "11111111-2222-3333-4444-555555555555";
        let tree = [4100, 4101];
        let mine = [listed(ID, Some(4101)), listed(OTHER, Some(9000))];
        assert_eq!(bound(Some(ID), ID, Some(&mine), &tree), Ok(()));
        // the page names another conversation than the one the row was started with
        assert_eq!(bound(Some(ID), OTHER, Some(&mine), &tree).unwrap_err(), "this row's Claude Code was started with another conversation");
        // a row this shell did not start with an id (a Shell row, a kept row), or no running row at all
        assert!(bound(None, ID, Some(&mine), &tree).unwrap_err().starts_with("omher does not know which conversation"));
        // the list did not answer, or does not show the row's session: cannot tell
        assert!(bound(Some(ID), ID, None, &tree).unwrap_err().contains("cannot tell"));
        assert!(bound(Some(ID), ID, Some(&[listed(ID, Some(9000))]), &tree).unwrap_err().contains("cannot tell"));
        assert!(bound(Some(ID), ID, Some(&[]), &tree).unwrap_err().contains("cannot tell"));
        // after /clear or /resume the row's Claude Code holds another conversation
        assert!(bound(Some(ID), ID, Some(&[listed(OTHER, Some(4100))]), &tree).unwrap_err().contains("now holds another conversation"));
        assert_eq!(started_with(Some(&ID.to_uppercase()), ID), Ok(()));
    }

    #[test]
    fn after_the_stop_a_conversation_still_open_elsewhere_or_an_unanswered_list_refuses() {
        let alive = |p: u32| p == 7000;
        assert_eq!(not_open(Some(&[]), ID, alive), Ok(()));
        // the stopped row's own entry, its process gone: not open
        assert_eq!(not_open(Some(&[listed(ID, Some(4101))]), ID, alive), Ok(()));
        // another terminal holds it
        assert_eq!(not_open(Some(&[listed(ID, Some(7000))]), ID, alive).unwrap_err(), "this conversation is open in another terminal on this computer; close it there first");
        assert!(not_open(None, ID, alive).unwrap_err().contains("cannot tell"));
        // this test's own process runs; a pid far past any in use does not
        assert!(pid_alive(std::process::id()));
        #[cfg(unix)]
        assert!(!pid_alive(i32::MAX as u32 - 7));
    }

    #[test]
    fn the_shell_records_the_conversation_it_starts_claude_code_with() {
        assert_eq!(crate::sessions::recorded_conv("claude", Some(ID), None).as_deref(), Some(ID));
        assert_eq!(crate::sessions::recorded_conv("claude", None, Some(&ID.to_uppercase())).as_deref(), Some(ID));
        assert_eq!(crate::sessions::recorded_conv("claude", None, None), None);
        assert_eq!(crate::sessions::recorded_conv("codex", Some(ID), None), None);
        assert_eq!(crate::sessions::recorded_conv("claude", Some("nope"), None), None);
        // a session that is not running is not stopped "successfully": the move asking for it is refused
        assert!(!crate::sessions::Sessions::new().close_wait(4242, Duration::from_millis(10)));
        assert_eq!(crate::sessions::Sessions::new().claude_conv(4242), None);
    }

    #[cfg(unix)]
    #[test]
    fn a_conversation_opened_here_during_the_move_is_refused_or_named() {
        let _serial = serial();
        use std::cell::Cell;
        // S-R1: opened in another terminal before the hash: refused, nothing sent there
        let r = rig("racehere", "2.1.332");
        let open = || Err::<(), Refusal>(Refusal::new("open_here", "this conversation is open in another terminal on this computer; close it there first"));
        let why = send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &open).unwrap_err();
        assert_eq!(why, "this conversation is open in another terminal on this computer; close it there first");
        assert!(r.files_there().is_empty(), "{:?}", r.files_there());
        let _ = std::fs::remove_dir_all(&r.dir);
        // opened while it streamed: the file landed, so the person is told it may be there and that both make two
        let r = rig("racelate", "2.1.332");
        let asked = Cell::new(0);
        let later = || {
            asked.set(asked.get() + 1);
            if asked.get() == 1 { Ok(()) } else { Err(Refusal::new("open_here", "this conversation is open in another terminal on this computer; close it there first")) }
        };
        let why = send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &later).unwrap_err();
        assert!(why.starts_with("this conversation is open in another terminal on this computer"), "{why}");
        assert!(why.contains("may now be on that computer") && why.contains("two separate conversations"), "{why}");
        assert!(r.arrived().exists());
        assert_eq!(asked.get(), 2);
        let _ = std::fs::remove_dir_all(&r.dir);
    }

    #[test]
    fn every_refusal_carries_a_code_and_the_values_the_page_words_it_with() {
        // review M2, M3, M6, M7: the page words a code in four languages; the English line is the fallback
        for (code, want) in [
            (97, "no_tmux"), (90, "no_claude"), (91, "config_dir"), (89, "not_yours"), (92, "no_projects"), (93, "not_same_folder"),
            (94, "already_there"), (95, "no_version"), (96, "no_hash"), (98, "write_failed"), (99, "arrived_wrong"), (255, "ssh"),
        ] {
            let r = remote_refusal(Some(code), "/w", "demo@mini: Permission denied (publickey).").unwrap();
            assert_eq!(r.code, want, "{code}");
            assert!(!r.stopped && !r.maybe_there);
        }
        assert_eq!(remote_refusal(Some(93), "/Users/demo/web-app", "").unwrap().folder.as_deref(), Some("/Users/demo/web-app"));
        // a login shell that reports the script's signal (dash: exit 143 and "Terminated")
        for code in [129, 130, 141, 143] {
            assert_eq!(remote_refusal(Some(code), "/w", "Terminated").unwrap().code, "signal", "{code}");
        }
        assert!(!is_signal_exit(128) && !is_signal_exit(255) && !is_signal_exit(99));
        assert_eq!(remote_refusal(Some(255), "/w", "demo@mini: Permission denied (publickey).").unwrap().line.as_deref(), Some("demo@mini: Permission denied (publickey)."));
        let older = check_outcome("omher-move-check 2.1.40 (Claude Code)\n", (2, 1, 332)).unwrap_err();
        assert_eq!((older.code, older.here.as_deref(), older.there.as_deref()), ("older", Some("2.1.332"), Some("2.1.40")));
        assert_eq!(check_outcome("", (2, 1, 0)).unwrap_err().code, "no_check");
        assert_eq!(started_with(None, ID).unwrap_err().code, "unknown_start");
        assert_eq!(not_open(None, ID, |_| true).unwrap_err().code, "open_silent");
        assert_eq!(Refusal::from("a host omher cannot use".to_string()).code, "other");
        let there = may_be_there(Refusal::new("unconfirmed", "that computer did not confirm the copy"));
        assert!(there.maybe_there && there.why.contains("two separate conversations"));
        // the page reads these names
        let v = serde_json::to_value(&there).unwrap();
        assert_eq!(v["code"], "unconfirmed");
        assert_eq!(v["maybeThere"], true);
        assert_eq!(v["stopped"], false);
        assert!(v.get("folder").is_none());
    }

    #[cfg(unix)]
    #[test]
    fn a_signal_after_the_file_is_in_place_says_it_may_be_there() {
        let _serial = serial();
        // review N-1: a stand-in `rm` signals the copy's own shell when it removes the temporary name after `ln` (the
        // window between `ln` and the done line); the file is in place, so the move must say it may be there. Under
        // every shell this computer has, as the login shell there and as its `sh` (CI on Linux: dash): a login shell
        // that runs the command in a child (dash) reports the script's TERM as exit 143 and "Terminated", one that
        // execs it (bash, zsh) is ended by the signal itself
        use std::os::unix::fs::PermissionsExt;
        let shells: Vec<&str> = ["/bin/sh", "/bin/bash", "/bin/dash", "/bin/zsh"].into_iter().filter(|p| Path::new(p).exists()).collect();
        assert!(!shells.is_empty());
        // each shell as the login shell that execs the command (as bash and zsh do for one command), and as one that
        // runs it in a child and waits (dash on CI's Ubuntu: then the login shell reports "Terminated", exit 143)
        for (sh, forks) in shells.iter().flat_map(|s| [(*s, false), (*s, true)]) {
            let r = rig(&format!("trapwindow-{}-{forks}", sh.rsplit('/').next().unwrap()), "2.1.332");
            let login = if forks {
                let w = r.dir.join("forking-login");
                std::fs::write(&w, format!("#!/bin/sh\nexec {sh} -c \"$2\"'; exit $?'\n")).unwrap();
                std::fs::set_permissions(&w, std::fs::Permissions::from_mode(0o755)).unwrap();
                w.to_string_lossy().into_owned()
            } else {
                sh.to_string()
            };
            std::fs::write(r.dir.join("login"), &login).unwrap();
            std::os::unix::fs::symlink(sh, r.dir.join("bin/sh")).unwrap();
            let rm = r.dir.join("bin/rm");
            std::fs::write(&rm, "#!/bin/sh\n/bin/rm \"$@\"\nfor a in \"$@\"; do t=\"$a\"; done\nb=$(basename \"$t\"); n=${b#.}; n=${n%.omher-part}\nif [ -e \"$(dirname \"$t\")/$n\" ]; then kill -TERM $PPID; fi\n").unwrap();
            std::fs::set_permissions(&rm, std::fs::Permissions::from_mode(0o755)).unwrap();
            // what the copy itself ends with there, for the record
            let (sz, sha) = sha256_of(open_plain(&r.here()).unwrap()).unwrap();
            let script = copy_script(&r.cwd(), ID, sz, &sha).unwrap();
            let (code, out, last) = run(r.prog.as_os_str(), "demo@mini", None, &script, Some(open_plain(&r.here()).unwrap()), COPY_WAIT).unwrap();
            eprintln!("{sh} (login shell forks: {forks}): exit {code:?}, stderr {last:?}, done line {}", out.contains(DONE_MARK));
            assert!(r.arrived().exists(), "{sh}");
            assert!(!out.contains(DONE_MARK), "{sh}");
            std::fs::remove_file(r.arrived()).unwrap();
            // and what the move says of it
            let why = send(r.prog.as_os_str(), &r.home, false, "mini", &r.root, ID, COPY_WAIT, &|| Ok(())).unwrap_err();
            assert!(r.arrived().exists(), "{sh}");
            assert!(why.maybe_there, "{sh} (forks: {forks}): {why:?}");
            let _ = std::fs::remove_dir_all(&r.dir);
        }
    }

    #[test]
    fn a_folder_named_in_a_refusal_is_one_short_clean_line() {
        // review N-2: the folder comes from the conversation file itself
        let root = temp("rawfolder");
        let long = format!("relative\u{1b}[31m\n{}", "x".repeat(10_000));
        put(&root, "-x", ID, &transcript(&long, "2.1.332", 1));
        let no = local(&root, ID).unwrap_err();
        assert_eq!(no.code, "not_posix");
        let f = no.folder.clone().unwrap();
        assert!(f.chars().count() <= FOLDER_SHOWN + 1, "{}", f.len());
        assert!(!f.chars().any(char::is_control), "{f:?}");
        assert!(!no.why.chars().any(char::is_control));
        assert!(no.why.chars().count() < FOLDER_SHOWN + 200);
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn a_panic_after_the_stop_reports_the_row_stopped() {
        // review S-1: the task's own record of the stop decides, not the panic
        let flag = std::sync::Arc::new(AtomicBool::new(false));
        let inner = std::sync::Arc::clone(&flag);
        let got: Result<Result<Sent, Refusal>, String> = std::thread::spawn(move || -> Result<Sent, Refusal> {
            inner.store(true, Ordering::SeqCst);
            panic!("after the stop");
        })
        .join()
        .map_err(|_| "task panicked".to_string());
        let no = joined(got, &flag).unwrap_err();
        assert!(no.stopped, "{no:?}");
        let quiet = AtomicBool::new(false);
        assert!(!joined::<Sent>(Err("task panicked".into()), &quiet).unwrap_err().stopped);
        assert_eq!(joined(Ok(Ok(7)), &quiet), Ok(7));
    }
}
