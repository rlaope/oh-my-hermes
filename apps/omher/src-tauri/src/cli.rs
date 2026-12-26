//! The read-only `omher` command line (BOUNDARY rule 80): what an agent or a script may ask omher from a shell.
//! `omher theme` is the one part that writes, and has its own file (theme_cli.rs).
//!
//! `omher ls`, `omher status`, `omher open <link>`, `omher theme`, `omher --skill` and `omher help` / `--help` are handled before
//! anything of the app starts ([`cli_main`]); any other first argument (none, an `omher://` link, a relay flag) is
//! left to the app as before. The commands read only omher's own owner-only files: the TERMINALS status files of
//! rule 34 (`~/.omher/terminals/<link id>.json`), `~/.omher/peers.json` and `~/.omher/custom-agents.json`. They write
//! nothing, use no network and start no app process or bridge. `open` checks the link as term_link.rs does and asks
//! the OS to open exactly `omher://terminal/<id>`, the program and the URL as separate arguments, never a shell
//! string. Of a status file only its link id, state, CLI, title, folder, wait kind and written time are printed.

use std::ffi::OsString;
use std::fs;
use std::io::{Read, Write};
use std::path::Path;

use serde_json::json;

use crate::term_share::{self, StatusFile};

/// The first arguments this module takes; every other one goes to the app.
pub const COMMANDS: [&str; 11] = [
    "ls", "status", "open", "help", "--help", "--skill", "--layout-skill",
    "theme",
    "daemon", "attach", "kill",
];

/// Bytes of a status file read at most (as the OMH tool reads them, omher_terminal_tool.py STATUS_MAX).
const STATUS_MAX: u64 = 16 * 1024;

pub const OK: i32 = 0;
pub const READ_ERROR: i32 = 1;
pub const USAGE: i32 = 2;

/// The manual for agents (`omher --skill`).
pub const SKILL: &str = "\
omher command line (read-only)

omher ls [--json]       TERMINALS sessions omher lists now, one per line:
                        link id, state, CLI, title, folder.
                        --json: one JSON array on one line; each item has
                        id, state, cli, title, folder, wait_kind, written_at, stale.
omher status [--json]   counts by state (working, waiting, done, other),
                        number of SSH peers and custom agents, and whether
                        the omher app runs (running, not running, unknown).
omher open <id|omher://terminal/<id>>
                        asks the OS to open that terminal in omher.
                        An id is 10 characters of a-z and 2-7.
omher theme list | check <id> | preview <id> | undo  [--json]
omher theme apply <id> [--allow-findings] [--json]
                        terminal themes in ~/.omher/term-themes/<id>/:
                        check says for each problem the field, its value and
                        one that passes; preview draws <id>/.preview.png;
                        apply shows a valid theme in the look omher is in,
                        dark or light, and says which. It refuses one that
                        check does not pass; --allow-findings only when the
                        person knows and wants it so. undo takes the last
                        apply back. Neither changes a theme's files.
omher --skill           this text.
omher --layout-skill    schema manual for customizing ~/.omher/layout.json.
omher help | --help     short usage.

Exit codes: 0 ok, 1 read error, 2 usage error (unknown option, bad link id).
theme also: 1 cannot write, or nothing to undo; 3 the theme has something to
change; 4 its picture was not measured (convert it to PNG or JPEG); 5 apply
refused a theme that check does not pass, and changed nothing.

state: working, news (rang or done, not yet seen), waiting, done, ended.
wait_kind: permission or question when a waiting CLI says, else null.
written_at: seconds since the epoch when omher last wrote the status.
stale: true when no omher app runs, so the file was left by a crash.

Read-only but for theme preview, apply and undo, which write the drawing
and the choice of theme: it reads omher's own owner-only files under
~/.omher, uses no network and starts no app process. Status files are
kept on macOS and Linux only, so ls is empty on Windows.
Multi-agent dispatch belongs to OMH Maestro, and typing into a terminal is
not here: a bot asks through its omh_omher_terminal tool, and only the
person's Allow on the card types it.

Opt-in local PTY daemon (macOS/Linux; OFF by default):
Enable in Settings > Terminal (\"Local PTY daemon\") or write
{\"enabled\":true} to ~/.omher/agent-cli.json (mode 0600).
Socket defaults to ~/.omher/daemon.sock (mode 0600).

omher daemon [stop] [--socket PATH]
                        run the persistent local PTY daemon (survives closing
                        omher desktop or terminal clients), or stop it.
omher attach <id|name> [--socket PATH]
                        attach interactively to a daemon PTY (Ctrl-] detaches).
omher kill <id|name> [--socket PATH]
                        stop and remove a daemon session.

OSC 7501 status reporting: any program may emit
  ESC ] 7501 ; state=<working|blocked|done|idle>[:app=<name>][:label=<text>] ST
(ST = ESC \\ or BEL) to update omher terminal badges natively.
";

const HELP: &str = "\
usage: omher ls [--json] | omher status [--json] | omher open <link id> | omher theme help | omher --skill | omher --layout-skill | omher help
       omher daemon [stop] [--socket PATH] | omher attach <id|name> [--socket PATH] | omher kill <id|name> [--socket PATH]
Read-only by default; local PTY daemon is opt-in. `omher --skill` prints the full manual for agents; `omher --layout-skill` prints the layout schema.
";

/// Opens one URL with the OS (a stub in tests, so tests never open anything).
pub type Opener = fn(&str) -> std::io::Result<()>;

/// `Some(exit code)` when `args[1]` is one of [`COMMANDS`], else None and the app starts as before.
pub fn cli_main(args: &[OsString]) -> Option<i32> {
    let cmd = args.get(1)?.to_str()?;
    if !COMMANDS.contains(&cmd) {
        return None;
    }
    let home = crate::user_home().ok();
    let (mut out, mut err) = (std::io::stdout(), std::io::stderr());
    Some(run(&args[1..], home.as_deref(), app_running, open_url, &mut out, &mut err))
}

/// The command in `args` (`args[0]` is the subcommand), against `home`.
pub fn run(args: &[OsString], home: Option<&Path>, running: fn() -> Option<bool>, opener: Opener, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let words: Option<Vec<&str>> = args.iter().map(|a| a.to_str()).collect();
    let Some(words) = words else {
        let _ = err.write_all(HELP.as_bytes());
        return USAGE;
    };
    let usage = |err: &mut dyn Write| {
        let _ = err.write_all(HELP.as_bytes());
        USAGE
    };
    match words.as_slice() {
        ["help"] | ["--help"] => {
            let _ = out.write_all(HELP.as_bytes());
            OK
        }
        ["--skill"] => {
            let _ = out.write_all(SKILL.as_bytes());
            OK
        }
        ["--layout-skill"] => {
            let _ = out.write_all(crate::layout::LAYOUT_GUIDE.as_bytes());
            OK
        }
        ["ls"] | ["ls", "--json"] => ls(home, running, words.len() == 2, out, err),
        ["status"] | ["status", "--json"] => status(home, running, words.len() == 2, out, err),
        ["open", link] => open(link, opener, err),
        ["theme", rest @ ..] => crate::theme_cli::run(rest, home, running, out, err),
        ["daemon", rest @ ..] => cmd_daemon(rest, home, out, err),
        ["attach", rest @ ..] => cmd_attach(rest, home, err),
        ["kill", rest @ ..] => cmd_kill(rest, home, out, err),
        _ => usage(err),
    }
}

/// One status file, as the command line shows it.
#[derive(Debug, PartialEq)]
pub struct Row {
    pub id: String,
    pub state: String,
    pub cli: String,
    pub title: String,
    pub folder: String,
    pub wait_kind: Option<String>,
    pub written_at: u64,
    pub stale: bool,
}

/// Read one status file: a plain file (not a link), at most [`STATUS_MAX`] bytes, of rule 34's shape and named by
/// its own link id. Every text is made one line again, so nothing in the file can steer the terminal.
fn read_row(path: &Path, id: &str) -> Result<Row, String> {
    let meta = fs::symlink_metadata(path).map_err(|e| e.to_string())?;
    if !meta.is_file() {
        return Err("not a plain file".into());
    }
    let mut buf = Vec::new();
    fs::File::open(path).map_err(|e| e.to_string())?.take(STATUS_MAX + 1).read_to_end(&mut buf).map_err(|e| e.to_string())?;
    if buf.len() as u64 > STATUS_MAX {
        return Err("too big".into());
    }
    let f: StatusFile = serde_json::from_slice(&buf).map_err(|_| "not a status file".to_string())?;
    if f.link != format!("omher://terminal/{id}") || !term_share::STATES.contains(&f.state.as_str()) {
        return Err("not a status file".into());
    }
    let wait_kind = f.wait.filter(|w| term_share::WAITS.contains(&w.as_str()));
    Ok(Row {
        id: id.to_string(),
        state: f.state,
        cli: term_share::one_line(&f.agent, 40),
        title: term_share::one_line(&f.title, term_share::TITLE_MAX),
        folder: term_share::one_line(&f.folder, 400),
        wait_kind,
        written_at: f.updated_at,
        stale: false,
    })
}

/// Every status file under `home`, sorted by link id. A file that cannot be read is skipped with a note on `err`;
/// `Err` only when the folder itself cannot be read. omher removes every file when it quits and the ones of gone
/// sessions when it starts, and rewrites a file only when its session changes, so age says nothing: a file is stale
/// exactly when no omher app runs (it was left by a crash).
pub fn rows(home: &Path, running: Option<bool>, err: &mut dyn Write) -> Result<Vec<Row>, String> {
    let dir = term_share::root(home);
    for p in [home.join(".omher"), dir.clone()] {
        if p.is_symlink() {
            return Err(format!("{} is a link", p.display()));
        }
    }
    let rd = match fs::read_dir(&dir) {
        Ok(rd) => rd,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(format!("{}: {e}", dir.display())),
    };
    let mut out = Vec::new();
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        let Some(id) = name.strip_suffix(".json") else { continue };
        if name.starts_with('.') {
            continue;
        }
        let got = if term_share::valid_id(id) { read_row(&e.path(), id) } else { Err("not a link id".into()) };
        match got {
            Ok(mut r) => {
                r.stale = running == Some(false);
                out.push(r);
            }
            Err(why) => {
                let _ = writeln!(err, "omher: skipped {}: {why}", term_share::one_line(&name, 80));
            }
        }
    }
    out.sort_by(|a, b| a.id.cmp(&b.id));
    Ok(out)
}

fn ls(home: Option<&Path>, running: fn() -> Option<bool>, as_json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let Some(home) = home else {
        let _ = writeln!(err, "omher: no home folder");
        return READ_ERROR;
    };
    let rows = match rows(home, running(), err) {
        Ok(r) => r,
        Err(why) => {
            let _ = writeln!(err, "omher: {why}");
            return READ_ERROR;
        }
    };
    if as_json {
        let items: Vec<serde_json::Value> = rows
            .iter()
            .map(|r| json!({"id": r.id, "state": r.state, "cli": r.cli, "title": r.title, "folder": r.folder, "wait_kind": r.wait_kind, "written_at": r.written_at, "stale": r.stale}))
            .collect();
        let _ = writeln!(out, "{}", serde_json::Value::Array(items));
    } else {
        for r in &rows {
            let state = if r.stale { format!("{} (stale)", r.state) } else { r.state.clone() };
            let _ = writeln!(out, "{}\t{}\t{}\t{}\t{}", r.id, state, r.cli, r.title, r.folder);
        }
    }
    OK
}

fn status(home: Option<&Path>, running: fn() -> Option<bool>, as_json: bool, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let Some(home) = home else {
        let _ = writeln!(err, "omher: no home folder");
        return READ_ERROR;
    };
    let app = running();
    let rows = match rows(home, app, err) {
        Ok(r) => r,
        Err(why) => {
            let _ = writeln!(err, "omher: {why}");
            return READ_ERROR;
        }
    };
    let count = |s: &str| rows.iter().filter(|r| r.state == s).count();
    let (working, waiting, done) = (count("working"), count("waiting"), count("done"));
    let other = rows.len() - working - waiting - done;
    let peers = crate::peers::read_peers(home).len();
    let agents = crate::custom_agents::load(home, crate::bridge::Os::current(), crate::sessions::is_program_file).agents.len();
    let app = match app {
        Some(true) => "running",
        Some(false) => "not running",
        None => "unknown",
    };
    if as_json {
        let v = json!({"terminals": {"working": working, "waiting": waiting, "done": done, "other": other}, "peers": peers, "custom_agents": agents, "app": app});
        let _ = writeln!(out, "{v}");
    } else {
        let _ = writeln!(out, "terminals: {working} working, {waiting} waiting, {done} done, {other} other");
        let _ = writeln!(out, "peers: {peers}\ncustom agents: {agents}\napp: {app}");
    }
    OK
}

fn open(link: &str, opener: Opener, err: &mut dyn Write) -> i32 {
    let id = if link.starts_with("omher://") { crate::term_link::link_id(link) } else { crate::term_link::is_link_id(link).then(|| link.to_string()) };
    let Some(id) = id else {
        let _ = writeln!(err, "omher: not a terminal link (omher://terminal/<10 characters of a-z and 2-7>)");
        return USAGE;
    };
    // the URL is built here from the checked id, never passed on as given
    match opener(&format!("omher://terminal/{id}")) {
        Ok(()) => OK,
        Err(e) => {
            let _ = writeln!(err, "omher: could not open the link: {e}");
            READ_ERROR
        }
    }
}

// ---------------------------------------------------------------------------------------------
// Opt-in local persistent PTY daemon
// ---------------------------------------------------------------------------------------------

fn require_agent_cli_opt_in(home: Option<&Path>, err: &mut dyn Write) -> Result<(), i32> {
    if crate::daemon::is_agent_cli_enabled(home) {
        return Ok(());
    }
    let _ = writeln!(
        err,
        "omher: local PTY daemon is disabled (opt-in off). Enable \"Local PTY daemon\" in Settings > Terminal, or write {{\"enabled\":true}} to ~/.omher/agent-cli.json (mode 0600)."
    );
    Err(READ_ERROR)
}

fn cmd_daemon(args: &[&str], home: Option<&Path>, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let mut socket: Option<&str> = None;
    let mut stop = false;
    let mut i = 0;
    while i < args.len() {
        match args[i] {
            "stop" if !stop => {
                stop = true;
                i += 1;
            }
            "--socket" if i + 1 < args.len() => {
                socket = Some(args[i + 1]);
                i += 2;
            }
            _ => {
                let _ = writeln!(err, "usage: omher daemon [stop] [--socket PATH]");
                return USAGE;
            }
        }
    }
    let path = match crate::daemon::resolve_socket_path(socket.map(Path::new), home) {
        Ok(p) => p,
        Err(e) => {
            let _ = writeln!(err, "omher: {e}");
            return READ_ERROR;
        }
    };
    if stop {
        return match crate::daemon::shutdown(&path) {
            Ok(()) => {
                let _ = writeln!(out, "{{\"ok\":true}}");
                OK
            }
            Err(e) => {
                let _ = writeln!(err, "omher: {e}");
                READ_ERROR
            }
        };
    }
    if let Err(code) = require_agent_cli_opt_in(home, err) {
        return code;
    }
    match crate::daemon::serve(&path, home) {
        Ok(()) => OK,
        Err(e) => {
            let _ = writeln!(err, "omher: {e}");
            READ_ERROR
        }
    }
}

fn cmd_attach(args: &[&str], home: Option<&Path>, err: &mut dyn Write) -> i32 {
    let mut target: Option<&str> = None;
    let mut socket: Option<&str> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i] {
            "--socket" if i + 1 < args.len() => {
                socket = Some(args[i + 1]);
                i += 2;
            }
            a if !a.starts_with('-') && target.is_none() => {
                target = Some(a);
                i += 1;
            }
            _ => {
                let _ = writeln!(err, "usage: omher attach <id|name> [--socket PATH]");
                return USAGE;
            }
        }
    }
    let Some(target) = target else {
        let _ = writeln!(err, "usage: omher attach <id|name> [--socket PATH]");
        return USAGE;
    };
    if let Err(code) = require_agent_cli_opt_in(home, err) {
        return code;
    }
    let sock = match crate::daemon::resolve_socket_path(socket.map(Path::new), home) {
        Ok(p) => p,
        Err(e) => {
            let _ = writeln!(err, "omher: {e}");
            return READ_ERROR;
        }
    };
    match crate::daemon::attach_interactive(&sock, target) {
        Ok(()) => OK,
        Err(e) => {
            let _ = writeln!(err, "omher: {e}");
            READ_ERROR
        }
    }
}

fn cmd_kill(args: &[&str], home: Option<&Path>, out: &mut dyn Write, err: &mut dyn Write) -> i32 {
    let mut target: Option<&str> = None;
    let mut socket: Option<&str> = None;
    let mut i = 0;
    while i < args.len() {
        match args[i] {
            "--socket" if i + 1 < args.len() => {
                socket = Some(args[i + 1]);
                i += 2;
            }
            a if !a.starts_with('-') && target.is_none() => {
                target = Some(a);
                i += 1;
            }
            _ => {
                let _ = writeln!(err, "usage: omher kill <id|name> [--socket PATH]");
                return USAGE;
            }
        }
    }
    let Some(target) = target else {
        let _ = writeln!(err, "usage: omher kill <id|name> [--socket PATH]");
        return USAGE;
    };
    if let Err(code) = require_agent_cli_opt_in(home, err) {
        return code;
    }
    let sock = match crate::daemon::resolve_socket_path(socket.map(Path::new), home) {
        Ok(p) => p,
        Err(e) => {
            let _ = writeln!(err, "omher: {e}");
            return READ_ERROR;
        }
    };
    match crate::daemon::kill(&sock, target) {
        Ok(id) => {
            let _ = writeln!(out, "{}", json!({"ok": true, "id": id, "killed": true}));
            OK
        }
        Err(e) => {
            let _ = writeln!(err, "omher: {e}");
            READ_ERROR
        }
    }
}

/// Ask the OS to open `url`: the program and each argument separate, no shell, nothing on stdin.
fn open_url(url: &str) -> std::io::Result<()> {
    #[cfg(target_os = "macos")]
    let (program, pre): (&str, &[&str]) = ("open", &[]);
    #[cfg(windows)]
    let (program, pre): (&str, &[&str]) = ("cmd", &["/c", "start", ""]);
    #[cfg(not(any(target_os = "macos", windows)))]
    let (program, pre): (&str, &[&str]) = ("xdg-open", &[]);
    let mut cmd = std::process::Command::new(program);
    cmd.args(pre).arg(url).stdin(std::process::Stdio::null());
    // inside a Linux AppImage the opener gets the host's environment, not AppRun's library paths
    crate::appimage::host_env(&mut cmd);
    let st = cmd.status()?;
    if st.success() {
        Ok(())
    } else {
        Err(std::io::Error::other(format!("{program} exited with {st}")))
    }
}

/// Whether an omher process other than this one runs, read from the process list without starting anything:
/// macOS through libproc, Linux through `/proc/<pid>/comm`; None elsewhere or when the list cannot be read.
/// Best effort: omher's own short-lived helpers (a relay, the update keeper) count as omher too.
fn app_running() -> Option<bool> {
    let me = std::process::id();
    #[cfg(target_os = "macos")]
    {
        // SAFETY: a null buffer asks only for the count
        let n = unsafe { libc::proc_listallpids(std::ptr::null_mut(), 0) };
        if n <= 0 {
            return None;
        }
        let mut pids = vec![0 as libc::c_int; n as usize + 64];
        let bytes = (pids.len() * std::mem::size_of::<libc::c_int>()) as libc::c_int;
        // SAFETY: the buffer holds `bytes` bytes and outlives the call
        let got = unsafe { libc::proc_listallpids(pids.as_mut_ptr().cast(), bytes) };
        if got <= 0 {
            return None;
        }
        for &pid in pids.iter().take(got as usize) {
            if pid <= 0 || pid as u32 == me {
                continue;
            }
            let mut name = [0u8; 256];
            // SAFETY: the buffer holds 256 bytes and outlives the call
            let len = unsafe { libc::proc_name(pid, name.as_mut_ptr().cast(), name.len() as u32) };
            if len > 0 && &name[..len as usize] == b"omher" {
                return Some(true);
            }
        }
        Some(false)
    }
    #[cfg(target_os = "linux")]
    {
        let rd = fs::read_dir("/proc").ok()?;
        for e in rd.flatten() {
            let Some(pid) = e.file_name().to_str().and_then(|s| s.parse::<u32>().ok()) else { continue };
            if pid != me && fs::read_to_string(e.path().join("comm")).is_ok_and(|c| c.trim_end() == "omher") {
                return Some(true);
            }
        }
        Some(false)
    }
    #[cfg(not(any(target_os = "macos", target_os = "linux")))]
    {
        let _ = me;
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicUsize, Ordering};

    fn args(a: &[&str]) -> Vec<OsString> {
        a.iter().map(OsString::from).collect()
    }

    fn home(tag: &str) -> PathBuf {
        let h = std::env::temp_dir().join(format!("omher-cli-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&h);
        fs::create_dir_all(term_share::root(&h)).unwrap();
        h
    }

    fn put(h: &Path, name: &str, body: &str) {
        fs::write(term_share::root(h).join(name), body).unwrap();
    }

    fn status_json(id: &str, state: &str, wait: Option<&str>) -> String {
        let mut v = json!({"link": format!("omher://terminal/{id}"), "title": "fix\u{1b}[2J the login", "agent": "claude", "folder": "~/code/web", "state": state,
            "started": 1_700_000_000u64, "last_line": "secret output", "updated_at": 1_700_000_100u64,
            "last_request": {"id": "r1", "outcome": "typed", "reason": "", "at": 1u64}});
        if let Some(w) = wait {
            v["wait"] = json!(w);
        }
        v.to_string()
    }

    fn yes() -> Option<bool> {
        Some(true)
    }
    fn no() -> Option<bool> {
        Some(false)
    }
    fn unknown() -> Option<bool> {
        None
    }

    static OPENED: AtomicUsize = AtomicUsize::new(0);
    fn stub_open(url: &str) -> std::io::Result<()> {
        assert_eq!(url, "omher://terminal/abcdefgh23");
        OPENED.fetch_add(1, Ordering::SeqCst);
        Ok(())
    }
    fn never_open(url: &str) -> std::io::Result<()> {
        panic!("opened {url}");
    }

    fn call(a: &[&str], h: Option<&Path>, running: fn() -> Option<bool>, opener: Opener) -> (i32, String, String) {
        let (mut out, mut err) = (Vec::new(), Vec::new());
        let code = run(&args(a), h, running, opener, &mut out, &mut err);
        (code, String::from_utf8(out).unwrap(), String::from_utf8(err).unwrap())
    }

    #[test]
    fn cli_takes_only_its_own_words_and_leaves_the_rest_to_the_app() {
        // the app's own launches and every relay flag start as before
        for other in [
            &["omher"][..],
            &["omher", "omher://terminal/abcdefgh23"],
            &["omher", "--statusline-relay", "default"],
            &["omher", "--claude-hook-relay"],
            &["omher", "--terminal-keeper"],
            &["omher", "--resume-exec", "/tmp/x"],
            &["omher", "LS"],
            &["omher", "list"],
            &["omher", "run"],
            &["omher", "wait"],
            &["omher", "read"],
            &["omher", "send"],
            &["omher", "-h"],
            &["omher", "x", "ls"],
            &["omher", "--statusline-relayx"],
        ] {
            assert_eq!(cli_main(&args(other)), None, "{other:?}");
        }
        // every subcommand is taken (help and the manual print without touching any file)
        assert_eq!(cli_main(&args(&["omher", "--skill"])), Some(OK));
        assert_eq!(cli_main(&args(&["omher", "help"])), Some(OK));
        assert_eq!(cli_main(&args(&["omher", "--help"])), Some(OK));
        assert_eq!(cli_main(&args(&["omher", "open", "nope"])), Some(USAGE));
        assert_eq!(cli_main(&args(&["omher", "ls", "--bogus"])), Some(USAGE));
        assert_eq!(cli_main(&args(&["omher", "status", "--json", "x"])), Some(USAGE));
        for c in COMMANDS {
            assert!(cli_main(&args(&["omher", c, "--no-such-option", "x"])).is_some(), "{c}");
        }
    }

    #[test]
    fn cli_ls_json_lists_good_files_skips_bad_ones_and_marks_stale() {
        let h = home("ls");
        put(&h, "abcdefgh23.json", &status_json("abcdefgh23", "waiting", Some("permission")));
        put(&h, "bbbbbbbbbb.json", &status_json("bbbbbbbbbb", "working", None));
        put(&h, "cccccccccc.json", "not json");
        put(&h, "dddddddddd.json", &status_json("eeeeeeeeee", "working", None)); // names another session
        put(&h, "ffffffffff.json", &status_json("ffffffffff", "running", None)); // not a state
        put(&h, "BAD.json", &status_json("abcdefgh23", "working", None));
        put(&h, "notes.md", "keep");
        fs::create_dir(term_share::root(&h).join("abcdefgh23.inbox")).unwrap();
        let (code, out, err) = call(&["ls", "--json"], Some(&h), yes, never_open);
        assert_eq!(code, OK, "{err}");
        assert_eq!(out.lines().count(), 1);
        let v: serde_json::Value = serde_json::from_str(&out).unwrap();
        let items = v.as_array().unwrap();
        assert_eq!(items.len(), 2);
        assert_eq!(items[0]["id"], "abcdefgh23");
        assert_eq!(items[0]["state"], "waiting");
        assert_eq!(items[0]["wait_kind"], "permission");
        assert_eq!(items[0]["written_at"], 1_700_000_100u64);
        assert_eq!(items[0]["title"], "fix [2J the login");
        assert_eq!(items[0]["stale"], false);
        assert_eq!(items[1]["wait_kind"], serde_json::Value::Null);
        // only these fields: no last line, no request, no command
        let mut keys: Vec<&str> = items[0].as_object().unwrap().keys().map(String::as_str).collect();
        keys.sort();
        assert_eq!(keys, ["cli", "folder", "id", "stale", "state", "title", "wait_kind", "written_at"]);
        assert!(!out.contains("secret output") && !out.contains("\u{1b}"));
        for bad in ["cccccccccc.json", "dddddddddd.json", "ffffffffff.json", "BAD.json"] {
            assert!(err.contains(&format!("skipped {bad}")), "{err}");
        }
        assert!(!err.contains("notes.md"));
        // no omher runs: every file was left by a crash; unknown: not marked
        let (_, out, _) = call(&["ls", "--json"], Some(&h), no, never_open);
        assert!(serde_json::from_str::<serde_json::Value>(&out).unwrap().as_array().unwrap().iter().all(|i| i["stale"] == true));
        let (_, out, _) = call(&["ls"], Some(&h), no, never_open);
        assert_eq!(out.lines().next().unwrap(), "abcdefgh23\twaiting (stale)\tclaude\tfix [2J the login\t~/code/web");
        let (_, out, _) = call(&["ls", "--json"], Some(&h), unknown, never_open);
        assert!(!out.contains("\"stale\":true"));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn cli_ls_and_status_with_no_files_and_with_an_unreadable_folder() {
        let h = std::env::temp_dir().join(format!("omher-cli-empty-{}", std::process::id()));
        let _ = fs::remove_dir_all(&h);
        fs::create_dir_all(&h).unwrap();
        assert_eq!(call(&["ls", "--json"], Some(&h), yes, never_open), (OK, "[]\n".into(), String::new()));
        let (code, out, _) = call(&["status", "--json"], Some(&h), unknown, never_open);
        assert_eq!(code, OK);
        let v: serde_json::Value = serde_json::from_str(&out).unwrap();
        assert_eq!(v, json!({"terminals": {"working": 0, "waiting": 0, "done": 0, "other": 0}, "peers": 0, "custom_agents": 0, "app": "unknown"}));
        assert_eq!(call(&["ls"], None, yes, never_open).0, READ_ERROR);
        #[cfg(unix)]
        {
            let elsewhere = h.join("elsewhere");
            fs::create_dir_all(&elsewhere).unwrap();
            fs::create_dir_all(h.join(".omher")).unwrap();
            std::os::unix::fs::symlink(&elsewhere, term_share::root(&h)).unwrap();
            assert_eq!(call(&["ls"], Some(&h), yes, never_open).0, READ_ERROR);
        }
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn cli_status_counts_states() {
        let h = home("status");
        for (id, state) in [("aaaaaaaaaa", "working"), ("bbbbbbbbbb", "working"), ("cccccccccc", "waiting"), ("dddddddddd", "done"), ("eeeeeeeeee", "news"), ("ffffffffff", "ended")] {
            put(&h, &format!("{id}.json"), &status_json(id, state, None));
        }
        let (code, out, _) = call(&["status"], Some(&h), no, never_open);
        assert_eq!(code, OK);
        assert_eq!(out, "terminals: 2 working, 1 waiting, 1 done, 2 other\npeers: 0\ncustom agents: 0\napp: not running\n");
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn cli_open_takes_only_a_terminal_link() {
        for good in ["abcdefgh23", "omher://terminal/abcdefgh23", "omher://terminal/abcdefgh23/"] {
            let before = OPENED.load(Ordering::SeqCst);
            assert_eq!(call(&["open", good], None, unknown, stub_open).0, OK, "{good}");
            assert_eq!(OPENED.load(Ordering::SeqCst), before + 1);
        }
        for bad in ["", "abcdefgh2", "ABCDEFGH23", "abcdefgh01", "abcdefgh23 --args", "omher://terminal/abcdefgh23?x", "omher://bot/abcdefgh23", "https://evil.example", "file:///etc/passwd", "-a", "\"; rm -rf ~"] {
            assert_eq!(call(&["open", bad], None, unknown, never_open).0, USAGE, "{bad}");
        }
        assert_eq!(call(&["open"], None, unknown, never_open).0, USAGE);
        assert_eq!(call(&["open", "abcdefgh23", "x"], None, unknown, never_open).0, USAGE);
        fn fails(_: &str) -> std::io::Result<()> {
            Err(std::io::Error::other("no opener"))
        }
        assert_eq!(call(&["open", "abcdefgh23"], None, unknown, fails).0, READ_ERROR);
    }

    #[test]
    fn cli_skill_names_every_subcommand_and_the_exit_codes() {
        let (code, out, _) = call(&["--skill"], None, unknown, never_open);
        assert_eq!(code, OK);
        for word in ["omher ls", "omher status", "omher open", "omher --skill", "omher help", "omher daemon", "omher attach", "omher kill", "Maestro", "--json", "0 ok", "1 read error", "2 usage error", "omh_omher_terminal", "Allow", "Read-only"] {
            assert!(out.contains(word), "{word}");
        }
        for removed in ["omher run", "omher wait", "omher read", "omher send"] {
            assert!(!out.contains(removed), "unexpected {removed}");
        }
        for field in ["id", "state", "cli", "title", "folder", "wait_kind", "written_at", "stale"] {
            assert!(out.contains(field), "{field}");
        }
        assert!(call(&["help"], None, unknown, never_open).1.starts_with("usage: omher ls"));
    }

    #[cfg(unix)]
    #[test]
    fn cli_opt_in_gate_blocks_when_disabled_and_works_against_daemon_when_enabled() {
        let h = home("optin-gate");
        let sock = h.join("daemon.sock");
        let sock_str = sock.to_string_lossy().into_owned();
        let daemon = crate::daemon::DaemonHandle::start(sock.clone(), Some(h.clone())).expect("start daemon");

        // Default OFF: daemon, attach, kill are blocked before touching the daemon.
        let (code, _, err) = call(&["daemon", "--socket", &sock_str], Some(&h), unknown, never_open);
        assert_eq!(code, READ_ERROR);
        assert!(err.contains("disabled"), "{err}");

        let (code, _, err) = call(&["attach", "--socket", &sock_str, "missing"], Some(&h), unknown, never_open);
        assert_eq!(code, READ_ERROR);
        assert!(err.contains("disabled"), "{err}");

        let (code, _, err) = call(&["kill", "--socket", &sock_str, "missing"], Some(&h), unknown, never_open);
        assert_eq!(code, READ_ERROR);
        assert!(err.contains("disabled"), "{err}");

        // Enable opt-in via owner-only ~/.omher/agent-cli.json.
        crate::daemon::set_agent_cli_enabled(&h, true).unwrap();

        // Spawn an interactive cat session on the daemon, then stop it via `omher kill`.
        let cat = crate::daemon::spawn(
            &sock,
            Some("cli-cat".into()),
            Some(h.to_string_lossy().into_owned()),
            vec!["/bin/cat".into()],
            Some(80),
            Some(24),
        )
        .expect("spawn cat on daemon");

        let (code, out, err) = call(&["kill", &cat.id, "--socket", &sock_str], Some(&h), unknown, never_open);
        assert_eq!(code, OK, "err={err}");
        let killed: serde_json::Value = serde_json::from_str(out.trim()).unwrap();
        assert_eq!(killed["killed"], true);
        assert_eq!(killed["id"], cat.id);

        // Disabling opt-in blocks again immediately.
        crate::daemon::set_agent_cli_enabled(&h, false).unwrap();
        let (code, _, err) = call(&["kill", &cat.id, "--socket", &sock_str], Some(&h), unknown, never_open);
        assert_eq!(code, READ_ERROR);
        assert!(err.contains("disabled"), "{err}");

        let (code, _, err) = call(&["attach", &cat.id, "--socket", &sock_str], Some(&h), unknown, never_open);
        assert_eq!(code, READ_ERROR);
        assert!(err.contains("disabled"), "{err}");

        // `omher daemon stop` stops the daemon even after opt-in is toggled off.
        let (code, _, err) = call(&["daemon", "stop", "--socket", &sock_str], Some(&h), unknown, never_open);
        assert_eq!(code, OK, "err={err}");

        daemon.shutdown();
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn cli_layout_skill_prints_schema_and_exits_ok() {
        let (code, out, err) = call(&["--layout-skill"], None, unknown, never_open);
        assert_eq!(code, OK);
        assert!(err.is_empty());
        for word in ["~/.omher/layout.json", "topBar", "kanban", "sidebar", "quickLinks", "accent", "focus-terminals", "omher://"] {
            assert!(out.contains(word), "missing {word}");
        }
        assert_eq!(cli_main(&args(&["omher", "--layout-skill"])), Some(OK));
        assert_eq!(cli_main(&args(&["omher", "--layout-skill", "extra"])), Some(USAGE));
    }
}
