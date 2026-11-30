//! The turn and approval boundaries a TERMINALS Claude Code reports through its own hooks (BOUNDARY rule 66), a
//! supplement to rule 58's hook-less reading (agent_state.rs), never a replacement. Ideas from 2rami/kasaterm (MIT),
//! code written fresh.
//!
//! With Settings › Terminal "Claude Code hooks" on, on the systems where the status line relay runs (macOS, Linux
//! outside an AppImage: [`RelayHost::enabled`]), a TERMINALS Claude Code starts with `--settings` holding a `hooks` key
//! ([`with_hooks`]) whose one command, for five events, is this binary as a relay: `omher --claude-hook-relay`, fixed,
//! run by Claude Code the way it runs the status line command. Claude Code's hooks reference
//! (code.claude.com/docs/en/hooks) says what this rests on:
//! * "Hook entries merge across settings levels rather than replacing each other", and `--settings` is the "Command
//!   line" level of that stack (settings.md: "Settings precedence, highest first: managed settings, command line,
//!   project local, shared project, user"); the CLI reference: "Values you set here override the same keys in your
//!   `settings.json` files for this session, but most lists merge with theirs." So the person's own hooks keep
//!   running; omher's are added beside them.
//! * "Async hooks can't block or control Claude's behavior: response fields like `decision`, `permissionDecision`, and
//!   `continue` have no effect" (every event but `SessionEnd` is `async`), and for a hook that exits 0 and prints
//!   nothing the outcome table says "Success". The relay always exits 0 and prints nothing, on stdout or stderr, so on
//!   `UserPromptSubmit` (whose plain stdout would be added "as context that Claude can see") nothing is added.
//! * A person's `disableAllHooks`, or an organisation's `allowManagedHooksOnly` ("Your user, project, local, and plugin
//!   hooks are blocked"), turns these off too: then no event comes and rule 58 alone decides, as before.
//!
//! The five events, each for one boundary (the smallest set that gives them):
//! * `UserPromptSubmit`: a turn starts ("Runs when a prompt is submitted, before Claude processes it").
//! * `Stop`: the turn is finished ("Runs when the main Claude Code agent has finished responding. Does not run if the
//!   stoppage occurred due to a user interrupt. API errors fire StopFailure instead." Both of those leave a line in
//!   the transcript, which rule 58 reads and which is then newer than this event).
//! * `PermissionRequest`: an approval dialog opens, at once ("Use this event when you need a signal the moment Claude
//!   asks for permission to use a tool"); the tool's name only tells an `AskUserQuestion` (a question) from an
//!   approval.
//! * `Notification`, matcher `permission_prompt|elicitation_dialog|elicitation_url_dialog`: the waits with no
//!   `PermissionRequest` ("Claude Code doesn't run PermissionRequest hooks for a sandboxed command's network
//!   request"), and an MCP server's question.
//! * `SessionEnd`: the session ended, so its record is removed (the only synchronous one, within the event's 1.5 s
//!   budget: `timeout` 1).
//!
//! The relay keeps, per conversation, only the latest event: `~/.omher/hooks/claude/<session id>.json` holding
//! `{event, at, tool?}` (`event` one of `prompt`, `stop`, `permission`, `question`; `at` its wall-clock time in ms;
//! `tool` only for a permission request, a checked tool name). It reads the hook input with a struct of four fields
//! ([`Input`]): the prompt, the tool's input, the command, every path, the transcript and every message are skipped by
//! the parser, never held. The folder and file are owner-only (0700 / 0600), the file is written through a temporary
//! file and a rename, and the shell checks it before each use ([`read`]). Bounds: one file per conversation of at most
//! [`RECORD_MAX`] bytes, at most [`FILES_MAX`] files, none kept past [`KEEP`]; the relay removes a conversation's file
//! at its `SessionEnd` and sweeps the rest on every write ([`sweep`]). Nothing is sent anywhere.

use std::ffi::OsString;
use std::fs::File;
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};

use crate::claude_usage::RelayHost;
use crate::sessions::is_uuid;

/// The first argument that turns the omher binary into the hook relay (checked in `main` before Tauri starts).
pub const HOOK_FLAG: &str = "--claude-hook-relay";
/// The largest record file the shell reads (a record is well under 200 bytes).
pub const RECORD_MAX: u64 = 1024;
/// Record files kept at most.
pub const FILES_MAX: usize = 256;
/// A record file older than this is removed by the next write.
pub const KEEP: Duration = Duration::from_secs(24 * 60 * 60);
/// A temporary file older than this was left by a write that never finished, and is removed.
const STALE_TMP: Duration = Duration::from_secs(60);
/// The longest tool name kept.
const TOOL_MAX: usize = 64;
/// The most of a hook's input the relay reads (a pasted prompt can be large; past this the event is dropped).
pub const INPUT_MAX: u64 = 8 * 1024 * 1024;
/// How long the relay waits for a whole hook input (Claude Code writes it at once and closes stdin; SessionEnd's
/// timeout is 1 s).
pub const INPUT_WAIT: Duration = Duration::from_millis(500);
/// How long the relay waits for the folder's lock before it drops its event.
pub const LOCK_WAIT: Duration = Duration::from_millis(300);
/// The events a record may hold.
pub const EVENTS: [&str; 4] = ["prompt", "stop", "permission", "question"];
/// The `Notification` types the relay is run for (a wait for the person with no `PermissionRequest`).
pub const NOTIFY_MATCHER: &str = "permission_prompt|elicitation_dialog|elicitation_url_dialog";

/// The only fields of a hook input the relay reads; serde skips every other field without keeping it.
#[derive(Debug, Default, Deserialize)]
pub struct Input {
    #[serde(default)]
    pub session_id: Option<String>,
    #[serde(default)]
    pub hook_event_name: Option<String>,
    #[serde(default)]
    pub tool_name: Option<String>,
    #[serde(default)]
    pub notification_type: Option<String>,
}

/// One conversation's latest event.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Hook {
    pub event: String,
    /// When the relay saw it: ms since the epoch.
    pub at: f64,
    /// A permission request's tool name, checked by [`tool_name`].
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub tool: Option<String>,
}

/// What the relay does with one input.
#[derive(Debug, PartialEq)]
pub enum Step {
    /// Keep `Hook` as the conversation's latest event.
    Keep(String, Hook),
    /// The conversation ended: remove its record.
    Forget(String),
}

fn now_ms() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs_f64() * 1000.0).unwrap_or(0.0)
}

/// A tool name as Claude Code names its tools (`Bash`, `AskUserQuestion`, `mcp__server__tool`): letters, digits and
/// `_ . : -`, at most [`TOOL_MAX`]; anything else is dropped.
pub fn tool_name(t: &str) -> Option<String> {
    (!t.is_empty() && t.len() <= TOOL_MAX && t.chars().all(|c| c.is_ascii_alphanumeric() || "_.:-".contains(c))).then(|| t.to_string())
}

/// What `input`, seen at `at`, means for its conversation, or `None` for an input without a conversation id that is a
/// UUID, an event omher does not take or a notification type it does not take.
pub fn step(input: &Input, at: f64) -> Option<Step> {
    let session = input.session_id.as_deref().filter(|s| is_uuid(s))?.to_ascii_lowercase();
    let keep = |event: &str, tool: Option<String>| Some(Step::Keep(session.clone(), Hook { event: event.into(), at, tool }));
    match input.hook_event_name.as_deref()? {
        "UserPromptSubmit" => keep("prompt", None),
        "Stop" => keep("stop", None),
        "PermissionRequest" => keep("permission", input.tool_name.as_deref().and_then(tool_name)),
        "Notification" => match input.notification_type.as_deref()? {
            "permission_prompt" => keep("permission", None),
            "elicitation_dialog" | "elicitation_url_dialog" => keep("question", None),
            _ => None,
        },
        "SessionEnd" => Some(Step::Forget(session)),
        _ => None,
    }
}

/// `<home>/.omher/hooks/claude`.
pub fn dir(home: &Path) -> PathBuf {
    home.join(".omher").join("hooks").join("claude")
}

/// The folder exists, is a real folder (not a link) and, on unix, is this user's and owner-only.
fn own_dir(d: &Path) -> bool {
    let Ok(m) = std::fs::symlink_metadata(d) else { return false };
    if !m.is_dir() {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no preconditions and cannot fail
        if m.uid() != unsafe { libc::geteuid() } || m.mode() & 0o077 != 0 {
            return false;
        }
    }
    true
}

/// Make `<home>/.omher/hooks/claude` owner-only, one level at a time, each looked at before anything is made in it:
/// `~/.omher` must be a folder of this user (made 0700 when missing), `hooks` and `claude` real folders (not links) of
/// this user, made 0700 when missing and set to 0700 otherwise. `None`, with nothing made past the level that failed,
/// when one is a link, someone else's, or cannot be made.
fn make_dir(home: &Path) -> Option<PathBuf> {
    let omher = home.join(".omher");
    if std::fs::symlink_metadata(&omher).is_err() {
        new_dir(&omher)?;
    }
    let m = std::fs::metadata(&omher).ok()?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no preconditions and cannot fail
        if m.uid() != unsafe { libc::geteuid() } {
            return None;
        }
    }
    if !m.is_dir() {
        return None;
    }
    let d = dir(home);
    for p in [omher.join("hooks"), d.clone()] {
        if std::fs::symlink_metadata(&p).is_err() {
            new_dir(&p)?;
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            if std::fs::symlink_metadata(&p).ok()?.is_dir() {
                std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o700)).ok()?;
            }
        }
        if !own_dir(&p) {
            return None;
        }
    }
    Some(d)
}

/// One folder, not its parents, 0700 on unix.
fn new_dir(p: &Path) -> Option<()> {
    let mut b = std::fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        b.mode(0o700);
    }
    b.create(p).ok()
}

/// The folder's lock (`.lock`, 0600, taken with `flock`), held until dropped; `None` when it is not free within
/// [`LOCK_WAIT`] or cannot be opened, and then the caller drops its event rather than write without it. Elsewhere than
/// unix (where no hooks are added) there is nothing to lock.
struct Held(#[allow(dead_code)] Option<File>);

fn lock(d: &Path) -> Option<Held> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
        use std::os::unix::io::AsRawFd;
        let f = File::options().read(true).write(true).create(true).mode(0o600).custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK).open(d.join(".lock")).ok()?;
        let m = f.metadata().ok()?;
        // SAFETY: geteuid has no preconditions and cannot fail
        if !m.is_file() || m.uid() != unsafe { libc::geteuid() } {
            return None;
        }
        let until = std::time::Instant::now() + LOCK_WAIT;
        loop {
            // SAFETY: flock on the descriptor of a file this function opened and keeps open
            if unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } == 0 {
                return Some(Held(Some(f)));
            }
            if std::time::Instant::now() >= until {
                return None;
            }
            std::thread::sleep(Duration::from_millis(5));
        }
    }
    #[cfg(not(unix))]
    {
        let _ = d;
        Some(Held(None))
    }
}

/// Open `path` for reading only when it is a regular file of this user that no one else may write, at most
/// [`RECORD_MAX`] bytes: without following a link and, on unix, without blocking (a FIFO put there is not waited on).
fn open_record(path: &Path) -> Option<File> {
    let mut open = File::options();
    open.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);
    }
    let f = open.open(path).ok()?;
    let m = f.metadata().ok().filter(|m| m.is_file() && m.len() <= RECORD_MAX)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        // SAFETY: geteuid has no preconditions and cannot fail
        if m.uid() != unsafe { libc::geteuid() } || m.mode() & 0o022 != 0 {
            return None;
        }
    }
    #[cfg(not(unix))]
    let _ = m;
    Some(f)
}

/// A record's contents, checked: a known event, a finite positive time, a tool name only on a permission and only one
/// [`tool_name`] keeps.
fn parse(bytes: &[u8]) -> Option<Hook> {
    let h: Hook = serde_json::from_slice(bytes).ok()?;
    let tool_ok = match &h.tool {
        None => true,
        Some(t) => h.event == "permission" && tool_name(t).as_deref() == Some(t.as_str()),
    };
    (EVENTS.contains(&h.event.as_str()) && h.at.is_finite() && h.at > 0.0 && tool_ok).then_some(h)
}

/// The latest event of conversation `session` (a UUID), from its record under `home`, checked before use: a regular
/// file (no link, no FIFO) of this user that no one else may write, at most [`RECORD_MAX`] bytes, holding a known
/// event ([`parse`]). `None` for anything else.
pub fn read(home: &Path, session: &str) -> Option<Hook> {
    if !is_uuid(session) {
        return None;
    }
    let f = open_record(&dir(home).join(format!("{}.json", session.to_ascii_lowercase())))?;
    let mut buf = Vec::new();
    f.take(RECORD_MAX + 1).read_to_end(&mut buf).ok()?;
    parse(&buf)
}

fn home_dir() -> Option<PathBuf> {
    std::env::var_os(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// [`read`] under this user's home folder (agent_state.rs asks it for a Claude Code row while the switch is on).
pub fn read_for(session: &str) -> Option<Hook> {
    read(&home_dir()?, session)
}

/// Remove from `d` temporary files over a minute old, records older than [`KEEP`], and then the oldest records
/// beyond [`FILES_MAX`]. Only names this module writes are touched.
pub fn sweep(d: &Path) {
    let Ok(entries) = std::fs::read_dir(d) else { return };
    let mut records: Vec<(SystemTime, PathBuf)> = Vec::new();
    for e in entries.flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        let Ok(m) = e.path().symlink_metadata() else { continue };
        let modified = m.modified().unwrap_or(UNIX_EPOCH);
        let age = modified.elapsed().unwrap_or_default();
        if name.starts_with('.') && name.ends_with(".tmp") {
            if age > STALE_TMP {
                let _ = std::fs::remove_file(e.path());
            }
        } else if name.strip_suffix(".json").is_some_and(is_uuid) {
            if age > KEEP {
                let _ = std::fs::remove_file(e.path());
            } else {
                records.push((modified, e.path()));
            }
        }
    }
    if records.len() > FILES_MAX {
        records.sort();
        for (_, p) in &records[..records.len() - FILES_MAX] {
            let _ = std::fs::remove_file(p);
        }
    }
}

/// Carry out `step` under `home`, holding the folder's lock ([`lock`]) from the read to the rename: replace the
/// conversation's record through a temporary file (0600) and a rename, unless the record already holds a later event
/// (async hooks can finish out of order, and run at once), or remove it. `Ok(false)` when nothing changed, the lock
/// not taken within [`LOCK_WAIT`] included.
pub fn apply(home: &Path, step: &Step) -> Result<bool, String> {
    static SEQ: AtomicU32 = AtomicU32::new(0);
    let d = make_dir(home).ok_or("no owner-only folder")?;
    let Some(_held) = lock(&d) else { return Ok(false) };
    sweep(&d);
    match step {
        Step::Forget(session) => {
            let f = d.join(format!("{session}.json"));
            Ok(std::fs::symlink_metadata(&f).is_ok() && std::fs::remove_file(&f).is_ok())
        }
        Step::Keep(session, hook) => {
            if read(home, session).is_some_and(|old| old.at > hook.at) {
                return Ok(false);
            }
            let tmp = d.join(format!(".{session}.{}.{}.tmp", std::process::id(), SEQ.fetch_add(1, Ordering::SeqCst)));
            let mut open = File::options();
            open.write(true).create_new(true);
            #[cfg(unix)]
            {
                use std::os::unix::fs::OpenOptionsExt;
                open.mode(0o600);
            }
            let body = serde_json::to_vec(hook).map_err(|e| e.to_string())?;
            let written = open.open(&tmp).and_then(|mut f| f.write_all(&body));
            let moved = written.and_then(|_| std::fs::rename(&tmp, d.join(format!("{session}.json"))));
            moved.map_err(|e| {
                let _ = std::fs::remove_file(&tmp);
                e.to_string()
            })?;
            Ok(true)
        }
    }
}

/// The first JSON value of `input` as an [`Input`], read on its own thread: at most [`INPUT_MAX`] bytes, and given up
/// after `wait` (an input that stays open, or never ends, cannot hold the relay). The parser stops after that one
/// value, so it never waits for the end of the input.
pub fn read_input<R: Read + Send + 'static>(input: R, wait: Duration) -> Option<Input> {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let r = std::io::BufReader::new(input.take(INPUT_MAX));
        let first = serde_json::Deserializer::from_reader(r).into_iter::<Input>().next().and_then(Result::ok);
        let _ = tx.send(first);
    });
    rx.recv_timeout(wait).ok().flatten()
}

/// The relay on `input` (Claude Code's hook JSON) at `at` under `home`: [`read_input`] (only [`Input`]'s fields), then
/// [`apply`]. Every failure is dropped: a missed event only leaves rule 58 to decide.
pub fn relay<R: Read + Send + 'static>(input: R, home: Option<&Path>, at: f64) {
    if let (Some(input), Some(home)) = (read_input(input, INPUT_WAIT), home) {
        if let Some(s) = step(&input, at) {
            let _ = apply(home, &s);
        }
    }
}

/// `omher --claude-hook-relay`: [`relay`] on stdin, then exit 0 having printed nothing, whatever happened: the panic
/// hook is silenced first, so even a panic writes nothing on stderr. Runs before any app start-up; the process ends
/// here, a reader thread still waiting on stdin with it.
pub fn relay_main() -> i32 {
    std::panic::set_hook(Box::new(|_| {}));
    let at = now_ms();
    let _ = std::panic::catch_unwind(|| relay(std::io::stdin(), home_dir().as_deref(), at));
    0
}

/// One hook handler: the relay at `exe` as a shell-form command, quoted as the status line relay's is.
fn handler(exe: &str, asynchronous: bool) -> Value {
    let command = format!("{} {HOOK_FLAG}", crate::claude_usage::sh_quote(exe));
    if asynchronous {
        json!({"type": "command", "command": command, "async": true, "timeout": 5})
    } else {
        json!({"type": "command", "command": command, "timeout": 1})
    }
}

/// The `hooks` value a TERMINALS Claude Code starts with: the relay at `exe` for the five events of rule 66.
pub fn hooks_value(exe: &str) -> Value {
    let all = |asynchronous: bool| json!([{"hooks": [handler(exe, asynchronous)]}]);
    json!({
        "UserPromptSubmit": all(true),
        "Stop": all(true),
        "PermissionRequest": all(true),
        "Notification": [{"matcher": NOTIFY_MATCHER, "hooks": [handler(exe, true)]}],
        "SessionEnd": all(false),
    })
}

/// The arguments a TERMINALS session of `agent_id` gets: `relay` (the status line relay's `--settings <json>`, or
/// nothing: claude_usage.rs `terminal_args`) with a `hooks` key added to the same JSON, or `--settings` holding only
/// `hooks` when `relay` is empty. Only for Claude Code, only with the switch `on`, only where the status line relay
/// runs ([`RelayHost::enabled`]) and with a home folder and an executable path that is UTF-8; otherwise `relay`
/// unchanged, so with the switch off nothing differs from before.
pub fn with_hooks(relay: Vec<OsString>, agent_id: &str, on: bool, host: &RelayHost) -> Vec<OsString> {
    if !on || agent_id != "claude" || !host.enabled() || host.home.is_none() {
        return relay;
    }
    let Some(exe) = host.exe.as_deref().and_then(Path::to_str) else { return relay };
    let mut settings = match relay.as_slice() {
        [] => Map::new(),
        [flag, body] if flag == "--settings" => match body.to_str().and_then(|b| serde_json::from_str::<Value>(b).ok()) {
            Some(Value::Object(m)) => m,
            _ => return relay,
        },
        _ => return relay,
    };
    settings.insert("hooks".into(), hooks_value(exe));
    vec!["--settings".into(), Value::Object(settings).to_string().into()]
}

#[cfg(test)]
mod tests {
    use super::*;

    const SID: &str = "0b0c7f7e-3c1e-4c55-9a39-3c7c1d1c2b6a";

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("omher-claude-hooks-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d.canonicalize().unwrap()
    }

    fn host(home: Option<&Path>, windows: bool, appimage: bool) -> RelayHost {
        RelayHost { home: home.map(Path::to_path_buf), exe: Some(PathBuf::from("/Applications/omher.app/Contents/MacOS/omher")), claude_config: None, windows, appimage }
    }

    fn input(v: &Value) -> Input {
        serde_json::from_value(v.clone()).unwrap()
    }

    /// Hook inputs reconstructed from the documented schema (code.claude.com/docs/en/hooks: the common input fields
    /// and each event's own), with a secret in every field omher does not take. None was recorded from a real
    /// Claude Code turn.
    fn fixtures() -> Vec<Value> {
        let common = |event: &str| {
            json!({"session_id": SID, "prompt_id": "550e8400-e29b-41d4-a716-446655440000",
                   "transcript_path": "/home/u/.claude/projects/SECRET-PATH/x.jsonl", "cwd": "/home/u/SECRET-CWD",
                   "scratchpad_dir": "/tmp/SECRET-SCRATCH", "permission_mode": "default", "hook_event_name": event,
                   "effort": {"level": "SECRET-EFFORT"}, "agent_id": "SECRET-AGENT", "agent_type": "SECRET-TYPE"})
        };
        let with = |event: &str, extra: Value| {
            let mut v = common(event);
            v.as_object_mut().unwrap().extend(extra.as_object().unwrap().clone());
            v
        };
        vec![
            with("UserPromptSubmit", json!({"prompt": "SECRET-PROMPT sk-ant-SECRETKEY", "session_title": "SECRET-TITLE"})),
            with("Stop", json!({"stop_hook_active": false, "last_assistant_message": "SECRET-ANSWER",
                                "background_tasks": [{"id": "t", "type": "shell", "status": "running", "description": "SECRET-DESC", "command": "SECRET-BG-COMMAND"}],
                                "session_crons": [{"id": "c", "schedule": "0 9 * * 1-5", "recurring": true, "prompt": "SECRET-CRON"}]})),
            with("PermissionRequest", json!({"tool_name": "Bash", "tool_input": {"command": "SECRET-COMMAND rm -rf /", "description": "SECRET-TOOL-DESC"},
                                             "permission_suggestions": [{"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": "SECRET-RULE"}], "behavior": "allow", "destination": "localSettings"}]})),
            with("Notification", json!({"message": "SECRET-MESSAGE", "title": "SECRET-NOTE-TITLE", "notification_type": "permission_prompt"})),
            with("Notification", json!({"message": "SECRET-ELICIT", "notification_type": "elicitation_dialog"})),
            with("SessionEnd", json!({"reason": "prompt_input_exit"})),
        ]
    }

    #[test]
    fn only_the_event_the_session_and_a_permission_s_tool_name_survive() {
        let home = tmp("filter");
        for (i, v) in fixtures().into_iter().enumerate() {
            let at = 1_795_000_000_000.0 + i as f64;
            relay(std::io::Cursor::new(v.to_string().into_bytes()), Some(&home), at);
            // what lands on disk, and what the shell reads back
            let file = dir(&home).join(format!("{SID}.json"));
            let disk = std::fs::read_to_string(&file).unwrap_or_default();
            assert!(!disk.contains("SECRET"), "{disk}");
            assert!(!disk.contains("sk-ant"), "{disk}");
            let event = v["hook_event_name"].as_str().unwrap();
            let got = read(&home, SID);
            match event {
                "UserPromptSubmit" => assert_eq!(got, Some(Hook { event: "prompt".into(), at, tool: None })),
                "Stop" => assert_eq!(got, Some(Hook { event: "stop".into(), at, tool: None })),
                "PermissionRequest" => assert_eq!(got, Some(Hook { event: "permission".into(), at, tool: Some("Bash".into()) })),
                "Notification" if v["notification_type"] == "permission_prompt" => assert_eq!(got, Some(Hook { event: "permission".into(), at, tool: None })),
                "Notification" => assert_eq!(got, Some(Hook { event: "question".into(), at, tool: None })),
                // the session ended: its record is gone
                _ => assert_eq!((got, file.exists()), (None, false)),
            }
            if event != "SessionEnd" {
                let keys: Vec<String> = serde_json::from_str::<Map<String, Value>>(&disk).unwrap().keys().cloned().collect();
                assert!(keys.iter().all(|k| ["event", "at", "tool"].contains(&k.as_str())), "{keys:?}");
            }
        }
    }

    #[test]
    fn anything_else_records_nothing() {
        let at = 5.0;
        let ok = |v: Value| step(&input(&v), at);
        // no session, one that is not a UUID, an event or notification omher does not take
        assert_eq!(ok(json!({"hook_event_name": "Stop"})), None);
        assert_eq!(ok(json!({"session_id": "../../x", "hook_event_name": "Stop"})), None);
        assert_eq!(ok(json!({"session_id": "abc123", "hook_event_name": "Stop"})), None);
        for e in ["PreToolUse", "PostToolUse", "SessionStart", "StopFailure", "SubagentStop", "Elicitation", "", "stop"] {
            assert_eq!(ok(json!({"session_id": SID, "hook_event_name": e})), None, "{e}");
        }
        for n in ["idle_prompt", "auth_success", "agent_completed", "plugin_notification", ""] {
            assert_eq!(ok(json!({"session_id": SID, "hook_event_name": "Notification", "notification_type": n})), None, "{n}");
        }
        assert_eq!(ok(json!({"session_id": SID, "hook_event_name": "Notification"})), None);
        // an id in capitals is the same conversation
        assert_eq!(ok(json!({"session_id": SID.to_ascii_uppercase(), "hook_event_name": "SessionEnd"})), Some(Step::Forget(SID.into())));
        // a tool name that is not one is dropped, the event kept
        for bad in ["Bash; rm -rf ~", "a b", "x\n", "é", &"x".repeat(65)] {
            let s = ok(json!({"session_id": SID, "hook_event_name": "PermissionRequest", "tool_name": bad}));
            assert_eq!(s, Some(Step::Keep(SID.into(), Hook { event: "permission".into(), at, tool: None })), "{bad:?}");
        }
        assert_eq!(tool_name("mcp__memory__create_entities").as_deref(), Some("mcp__memory__create_entities"));
        assert_eq!(tool_name("AskUserQuestion").as_deref(), Some("AskUserQuestion"));
        // input that is not JSON, or a field of another type: nothing, and nothing written
        let home = tmp("junk");
        for junk in ["not json", "{\"session_id\": 5, \"hook_event_name\": \"Stop\"}", "", "[]"] {
            relay(std::io::Cursor::new(junk.as_bytes().to_vec()), Some(&home), at);
        }
        relay(std::io::Cursor::new(json!({"session_id": SID, "hook_event_name": "Stop"}).to_string().into_bytes()), None, at);
        assert!(!dir(&home).join(format!("{SID}.json")).exists());
    }

    #[test]
    fn a_later_event_is_never_replaced_by_an_earlier_one() {
        let home = tmp("order");
        let keep = |event: &str, at: f64| Step::Keep(SID.into(), Hook { event: event.into(), at, tool: None });
        assert!(apply(&home, &keep("prompt", 10.0)).unwrap());
        assert!(apply(&home, &keep("stop", 30.0)).unwrap());
        // the prompt's relay finishing after the stop's (async hooks): the stop stays
        assert!(!apply(&home, &keep("prompt", 20.0)).unwrap());
        assert_eq!(read(&home, SID).unwrap().event, "stop");
        assert!(apply(&home, &keep("prompt", 40.0)).unwrap());
        assert_eq!(read(&home, SID).unwrap().event, "prompt");
        assert!(apply(&home, &Step::Forget(SID.into())).unwrap());
        assert!(!apply(&home, &Step::Forget(SID.into())).unwrap());
        assert_eq!(read(&home, SID), None);
    }

    #[cfg(unix)]
    #[test]
    fn the_folder_and_record_are_owner_only_and_checked_before_use() {
        use std::os::unix::fs::PermissionsExt;
        let home = tmp("perm");
        std::fs::create_dir_all(home.join(".omher/hooks")).unwrap();
        std::fs::set_permissions(home.join(".omher/hooks"), std::fs::Permissions::from_mode(0o755)).unwrap();
        apply(&home, &Step::Keep(SID.into(), Hook { event: "stop".into(), at: 1.0, tool: None })).unwrap();
        let mode = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(&home.join(".omher/hooks")), 0o700);
        assert_eq!(mode(&dir(&home)), 0o700);
        let file = dir(&home).join(format!("{SID}.json"));
        assert_eq!(mode(&file), 0o600);
        assert!(read(&home, SID).is_some());
        // a record others may write is not read
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o622)).unwrap();
        assert_eq!(read(&home, SID), None);
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        // nor one too large, nor a link, nor a FIFO, nor a record with a field out of shape
        let other = "11111111-2222-4333-8444-555555555555";
        let path = |s: &str| dir(&home).join(format!("{s}.json"));
        std::fs::write(path(other), format!("{{\"event\":\"stop\",\"at\":1,\"tool\":null,\"x\":\"{}\"}}", "a".repeat(1100))).unwrap();
        assert_eq!(read(&home, other), None);
        std::fs::remove_file(path(other)).unwrap();
        std::os::unix::fs::symlink(&file, path(other)).unwrap();
        assert_eq!(read(&home, other), None);
        std::fs::remove_file(path(other)).unwrap();
        let fifo = std::ffi::CString::new(path(other).to_string_lossy().as_bytes()).unwrap();
        // SAFETY: a valid C string path
        assert_eq!(unsafe { libc::mkfifo(fifo.as_ptr(), 0o600) }, 0);
        assert_eq!(read(&home, other), None, "a FIFO is never waited on");
        std::fs::remove_file(path(other)).unwrap();
        for bad in [json!({"event": "busy", "at": 1}), json!({"event": "stop", "at": -1}), json!({"event": "stop", "at": 1, "tool": "Bash"}),
                    json!({"event": "permission", "at": 1, "tool": "rm -rf"}), json!({"event": "stop"}), json!([1])] {
            std::fs::write(path(other), bad.to_string()).unwrap();
            std::fs::set_permissions(path(other), std::fs::Permissions::from_mode(0o600)).unwrap();
            assert_eq!(read(&home, other), None, "{bad}");
        }
        std::fs::write(path(other), json!({"event": "permission", "at": 2, "tool": "AskUserQuestion"}).to_string()).unwrap();
        assert_eq!(read(&home, other).unwrap().tool.as_deref(), Some("AskUserQuestion"));
        // a session id that is not a UUID is never a path
        assert_eq!(read(&home, "../x"), None);
        // a folder that is a link, or open to others after the fact, gets no write
        let home2 = tmp("perm-link");
        std::fs::create_dir_all(home2.join(".omher")).unwrap();
        std::os::unix::fs::symlink(&home, home2.join(".omher/hooks")).unwrap();
        assert!(apply(&home2, &Step::Keep(SID.into(), Hook { event: "stop".into(), at: 9.0, tool: None })).is_err());
        // review S5: nothing was made through the link before it was refused
        assert!(!home.join("claude").exists(), "a folder was created inside the link's target");
    }

    /// Review S1: the read, compare and rename happen under a lock on the folder; a relay that cannot take it within
    /// LOCK_WAIT drops its event (rule 58 decides) instead of writing unlocked or failing.
    #[cfg(unix)]
    #[test]
    fn a_held_lock_drops_the_event_within_a_short_wait_and_never_writes_past_it() {
        use std::os::unix::io::AsRawFd;
        let home = tmp("lock");
        apply(&home, &Step::Keep(SID.into(), Hook { event: "prompt".into(), at: 1.0, tool: None })).unwrap();
        let held = File::options().read(true).write(true).create(true).open(dir(&home).join(".lock")).unwrap();
        // SAFETY: flock on a descriptor this test holds open
        assert_eq!(unsafe { libc::flock(held.as_raw_fd(), libc::LOCK_EX) }, 0);
        let t0 = std::time::Instant::now();
        let r = apply(&home, &Step::Keep(SID.into(), Hook { event: "stop".into(), at: 2.0, tool: None }));
        assert!(t0.elapsed() < Duration::from_secs(1), "{:?}", t0.elapsed());
        assert_eq!(r, Ok(false));
        assert_eq!(read(&home, SID).unwrap().event, "prompt");
        drop(held);
        assert_eq!(apply(&home, &Step::Keep(SID.into(), Hook { event: "stop".into(), at: 2.0, tool: None })), Ok(true));
        // many relays at once, events in any order: the latest always stays
        let threads: Vec<_> = (0..16)
            .map(|n| {
                let home = home.clone();
                std::thread::spawn(move || {
                    for k in 0..20 {
                        let at = 10.0 + ((n * 37 + k * 11) % 320) as f64;
                        let _ = apply(&home, &Step::Keep(SID.into(), Hook { event: "prompt".into(), at, tool: None }));
                    }
                })
            })
            .collect();
        for t in threads {
            t.join().unwrap();
        }
        let last = (0..16).flat_map(|n| (0..20).map(move |k| 10.0 + ((n * 37 + k * 11) % 320) as f64)).fold(0.0, f64::max);
        assert_eq!(read(&home, SID).unwrap().at, last);
    }

    /// Review S3: an input that never ends, or one larger than INPUT_MAX, is given up within INPUT_WAIT; the relay
    /// records nothing and returns.
    #[test]
    fn an_open_or_huge_stdin_never_holds_the_relay() {
        struct Never;
        impl Read for Never {
            fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
                std::thread::sleep(Duration::from_secs(3));
                Ok(0)
            }
        }
        let home = tmp("stdin");
        let t0 = std::time::Instant::now();
        relay(Never, Some(&home), 1.0);
        assert!(t0.elapsed() < Duration::from_millis(1500), "{:?}", t0.elapsed());
        // a complete event followed by an input that stays open is still taken: the parser stops after one value
        struct ThenNever(std::io::Cursor<Vec<u8>>);
        impl Read for ThenNever {
            fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
                match self.0.read(b)? {
                    0 => Never.read(b),
                    n => Ok(n),
                }
            }
        }
        let ev = json!({"session_id": SID, "hook_event_name": "Stop"}).to_string() + "\n";
        let t0 = std::time::Instant::now();
        relay(ThenNever(std::io::Cursor::new(ev.into_bytes())), Some(&home), 5.0);
        assert!(t0.elapsed() < Duration::from_millis(1500), "{:?}", t0.elapsed());
        assert_eq!(read(&home, SID).map(|h| h.event), Some("stop".into()));
        // a prompt past the size cap is not read to its end: nothing recorded
        let huge = format!("{{\"session_id\":\"{SID}\",\"prompt\":\"{}\",\"hook_event_name\":\"UserPromptSubmit\"}}", "x".repeat(INPUT_MAX as usize + 10));
        relay(std::io::Cursor::new(huge.into_bytes()), Some(&home), 9.0);
        assert_eq!(read(&home, SID).map(|h| h.event), Some("stop".into()));
    }

    /// The child side of [`relay_starts_through_sh_answers_and_exits_0`] and [`relay_lag_bench`]: run as this test
    /// binary re-started through `sh -c`, it is the relay (stdin in, the record under `$HOME`), stamping as
    /// `relay_main` does. A no-op in an ordinary run.
    #[test]
    fn lag_child() {
        if std::env::var_os("OMHER_HOOK_LAG_CHILD").is_none() {
            return;
        }
        let at = now_ms();
        relay(std::io::stdin(), home_dir().as_deref(), at);
    }

    /// The relay's command line as Claude Code runs it: the omher binary named by `OMHER_RELAY_EXE` (`omher
    /// --claude-hook-relay`), else this test binary standing in for it (a test harness starts more slowly than
    /// omher's `main`, so it overstates any lag).
    #[cfg(unix)]
    fn relay_command() -> (String, bool) {
        match std::env::var_os("OMHER_RELAY_EXE") {
            Some(exe) => (format!("{} {HOOK_FLAG}", crate::claude_usage::sh_quote(&exe.to_string_lossy())), true),
            None => (format!("{} claude_hooks::tests::lag_child --exact --test-threads=1 -q", crate::claude_usage::sh_quote(&std::env::current_exe().unwrap().to_string_lossy())), false),
        }
    }

    /// One start of the relay through `sh -c`, as Claude Code starts a hook, with a Stop event on stdin: how many ms
    /// its stamp trails the time taken right before the start. Panics unless it exits 0 having written its record.
    #[cfg(unix)]
    fn relay_once(command: &str, home: &Path) -> f64 {
        let _ = std::fs::remove_file(dir(home).join(format!("{SID}.json")));
        let body = json!({"session_id": SID, "hook_event_name": "Stop", "last_assistant_message": "x"}).to_string();
        let t0 = now_ms();
        let mut child = std::process::Command::new("/bin/sh")
            .arg("-c")
            .arg(command)
            .env("HOME", home)
            .env("OMHER_HOOK_LAG_CHILD", "1")
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
            .unwrap();
        child.stdin.take().unwrap().write_all(body.as_bytes()).unwrap();
        assert!(child.wait().unwrap().success(), "the relay exits 0");
        read(home, SID).expect("the relay wrote its record").at - t0
    }

    /// In every run, with no load: the relay starts through `sh -c`, takes its input, exits 0 and writes its record,
    /// stamped after its start; and the page's allowance is the one [`relay_lag_bench`] measured.
    #[cfg(unix)]
    #[test]
    fn relay_starts_through_sh_answers_and_exits_0() {
        let page = include_str!("../../src/sessions/agentState.ts").replace("\r\n", "\n");
        assert!(page.contains("export const HOOK_LAG_MS = 250;"), "the page's allowance is the one the bench measured");
        let home = tmp("start");
        let (command, _) = relay_command();
        assert!(relay_once(&command, &home) >= 0.0, "a stamp before its start");
    }

    /// Busy loops for the bench, killed and reaped when dropped, so a panic in the bench cannot leave them running.
    #[cfg(unix)]
    struct Busy(Vec<std::process::Child>);

    #[cfg(unix)]
    impl Busy {
        fn start(k: usize) -> Busy {
            let mut b = Busy(Vec::new());
            for _ in 0..k {
                b.0.push(std::process::Command::new("/bin/sh").arg("-c").arg("while :; do :; done").spawn().unwrap());
            }
            b
        }
    }

    #[cfg(unix)]
    impl Drop for Busy {
        fn drop(&mut self) {
            for c in self.0.iter_mut() {
                let _ = c.kill();
                let _ = c.wait();
            }
        }
    }

    /// Review N1, a development tool like ssh_bench.rs: how late the relay's stamp is. Ignored by default, and it
    /// returns at once unless `OMHER_HOOK_LAG_BENCH=1` is set too:
    /// `OMHER_HOOK_LAG_BENCH=1 [OMHER_RELAY_EXE=<debug or release omher>] cargo test --lib
    /// claude_hooks::tests::relay_lag_bench -- --ignored --nocapture`. The parent takes the time right before it starts
    /// the relay through `sh -c`, as Claude Code does, and reads the stamp the relay wrote: one start not counted (macOS
    /// checks a binary it has not seen on its first start: 1.3 to 2.2 s for a fresh copy, rule 66's known limit), then
    /// 20 runs idle, 20 beside 4 busy processes and 20 beside one busy process per CPU. The page's allowance
    /// (agentState.ts `HOOK_LAG_MS`, 250 ms) must cover the worst run of the first two. Measured on macOS, 14 CPUs,
    /// debug omher (8c10f73a3 and after): median 7 to 9 ms idle and with 4 busy, 14 to 18 ms with all 14 busy; worst
    /// 37 to 44 ms with all 14 busy.
    #[cfg(unix)]
    #[test]
    #[ignore = "loads every CPU for a few seconds; run with OMHER_HOOK_LAG_BENCH=1 (see the doc comment)"]
    fn relay_lag_bench() {
        if std::env::var("OMHER_HOOK_LAG_BENCH").as_deref() != Ok("1") {
            eprintln!("skipped: set OMHER_HOOK_LAG_BENCH=1 to measure the relay's lag");
            return;
        }
        const PAGE_ALLOWANCE_MS: f64 = 250.0;
        let home = tmp("lag");
        let (command, real) = relay_command();
        let measure = |n: usize| -> Vec<f64> { (0..n).map(|_| relay_once(&command, &home)).collect() };
        let stats = |v: &mut Vec<f64>| {
            v.sort_by(|a, b| a.total_cmp(b));
            (v[v.len() / 2], v[v.len() * 95 / 100], v[v.len() - 1])
        };
        let cpus = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
        let first = measure(1)[0];
        let mut idle = measure(20);
        let mut four = {
            let _load = Busy::start(4);
            measure(20)
        };
        let mut full = {
            let _load = Busy::start(cpus);
            measure(20)
        };
        let who = if real { "omher binary" } else { "test binary standing in" };
        let (a, b, c) = (stats(&mut idle), stats(&mut four), stats(&mut full));
        eprintln!("relay stamp lag ms ({who}; median, p95, max): first start {first:.0}, idle {a:.0?}, 4 busy {b:.0?}, {cpus} busy {c:.0?}");
        assert!(a.2 < PAGE_ALLOWANCE_MS && b.2 < PAGE_ALLOWANCE_MS, "idle {a:?} / 4 busy {b:?} exceed the page's allowance");
        assert!(idle.iter().chain(&four).chain(&full).all(|l| *l >= 0.0), "a stamp before its start");
    }

    /// Review S2: the relay silences the panic hook before anything else, so even a panic prints nothing on stderr.
    #[test]
    fn the_relay_silences_panics_first() {
        let src = include_str!("claude_hooks.rs").replace("\r\n", "\n");
        let body = &src[src.find("pub fn relay_main() -> i32 {").unwrap()..];
        let first = body.lines().nth(1).unwrap().trim();
        assert_eq!(first, "std::panic::set_hook(Box::new(|_| {}));");
    }

    #[test]
    fn old_and_extra_records_are_swept_and_only_this_module_s_names() {
        let home = tmp("sweep");
        let d = make_dir(&home).unwrap();
        let id = |n: usize| format!("{n:08x}-0000-4000-8000-000000000000");
        let old = SystemTime::now() - KEEP - Duration::from_secs(5);
        for n in 0..FILES_MAX + 3 {
            let p = d.join(format!("{}.json", id(n)));
            std::fs::write(&p, "{}").unwrap();
            // the first three are the oldest
            let t = if n < 3 { SystemTime::now() - Duration::from_secs(600 - n as u64) } else { SystemTime::now() - Duration::from_secs(10) };
            std::fs::File::options().write(true).open(&p).unwrap().set_modified(t).unwrap();
        }
        let stale = d.join(format!("{}.json", id(9999)));
        std::fs::write(&stale, "{}").unwrap();
        std::fs::File::options().write(true).open(&stale).unwrap().set_modified(old).unwrap();
        let (tmp_old, tmp_new, other) = (d.join(".x.1.0.tmp"), d.join(".x.2.0.tmp"), d.join("notes.txt"));
        for p in [&tmp_old, &tmp_new, &other] {
            std::fs::write(p, "x").unwrap();
        }
        std::fs::File::options().write(true).open(&tmp_old).unwrap().set_modified(SystemTime::now() - Duration::from_secs(120)).unwrap();
        sweep(&d);
        assert!(!stale.exists(), "past KEEP");
        assert!(!tmp_old.exists() && tmp_new.exists() && other.exists());
        let left = std::fs::read_dir(&d).unwrap().filter(|e| e.as_ref().unwrap().file_name().to_string_lossy().ends_with(".json")).count();
        assert_eq!(left, FILES_MAX);
        for n in 0..3 {
            assert!(!d.join(format!("{}.json", id(n))).exists(), "the oldest go first");
        }
    }

    #[test]
    fn the_hooks_run_the_relay_for_five_events_and_decide_nothing() {
        let h = hooks_value("/Applications/omher.app/Contents/MacOS/omher");
        let events: Vec<&String> = h.as_object().unwrap().keys().collect();
        assert_eq!(events, ["Notification", "PermissionRequest", "SessionEnd", "Stop", "UserPromptSubmit"]);
        for (event, groups) in h.as_object().unwrap() {
            let groups = groups.as_array().unwrap();
            assert_eq!(groups.len(), 1, "{event}");
            let hooks = groups[0]["hooks"].as_array().unwrap();
            assert_eq!(hooks.len(), 1, "{event}");
            assert_eq!(hooks[0]["type"], "command");
            assert_eq!(hooks[0]["command"], "/Applications/omher.app/Contents/MacOS/omher --claude-hook-relay");
            // async: nothing it could print decides; SessionEnd within its 1.5 s budget, never raising it
            if event == "SessionEnd" {
                assert_eq!((hooks[0].get("async"), &hooks[0]["timeout"]), (None, &json!(1)));
            } else {
                assert_eq!((&hooks[0]["async"], &hooks[0]["timeout"]), (&json!(true), &json!(5)));
            }
            let keys: Vec<&String> = hooks[0].as_object().unwrap().keys().collect();
            assert!(keys.iter().all(|k| ["type", "command", "async", "timeout"].contains(&k.as_str())), "{keys:?}");
            assert_eq!(groups[0].get("matcher").and_then(Value::as_str), (event == "Notification").then_some(NOTIFY_MATCHER));
        }
        // a path with a quote is one shell word
        assert_eq!(hooks_value("/x/it's/omher")["Stop"][0]["hooks"][0]["command"], "'/x/it'\"'\"'s/omher' --claude-hook-relay");
    }

    #[test]
    fn the_settings_carry_hooks_only_with_the_switch_on_for_claude_where_the_relay_runs() {
        let home = tmp("args");
        let on = host(Some(&home), false, false);
        let line = json!({"statusLine": {"type": "command", "command": "/o/omher --statusline-relay default"}}).to_string();
        let relay = vec![OsString::from("--settings"), OsString::from(line.clone())];
        // off: exactly what the status line relay gave, nothing (or the statusLine alone)
        assert!(with_hooks(Vec::new(), "claude", false, &on).is_empty());
        assert_eq!(with_hooks(relay.clone(), "claude", false, &on), relay);
        // on, no status line of their own: --settings holding only hooks, as one argument
        let args = with_hooks(Vec::new(), "claude", true, &on);
        assert_eq!(args.len(), 2);
        assert_eq!(args[0], "--settings");
        let s: Value = serde_json::from_str(args[1].to_str().unwrap()).unwrap();
        assert_eq!(s.as_object().unwrap().keys().collect::<Vec<_>>(), ["hooks"]);
        assert_eq!(s["hooks"], hooks_value("/Applications/omher.app/Contents/MacOS/omher"));
        // on, with the status line relay: one --settings holding both, the statusLine unchanged
        let args = with_hooks(relay.clone(), "claude", true, &on);
        assert_eq!(args.len(), 2);
        let s: Value = serde_json::from_str(args[1].to_str().unwrap()).unwrap();
        assert_eq!(s["statusLine"], serde_json::from_str::<Value>(&line).unwrap()["statusLine"]);
        assert_eq!(s.as_object().unwrap().len(), 2);
        // Windows, an AppImage, no home, a path that is not UTF-8, any other agent: unchanged
        for h in [host(Some(&home), true, false), host(Some(&home), false, true), host(None, false, false)] {
            assert!(with_hooks(Vec::new(), "claude", true, &h).is_empty());
            assert_eq!(with_hooks(relay.clone(), "claude", true, &h), relay);
        }
        #[cfg(unix)]
        {
            use std::os::unix::ffi::OsStrExt;
            let odd = RelayHost { exe: Some(PathBuf::from(std::ffi::OsStr::from_bytes(b"/x/\xff/omher"))), ..host(Some(&home), false, false) };
            assert!(with_hooks(Vec::new(), "claude", true, &odd).is_empty());
        }
        for agent in ["codex", "omo", "omh", "pi", "opencode", "gemini", "shell", "claude -p", ""] {
            assert!(with_hooks(Vec::new(), agent, true, &on).is_empty(), "{agent}");
        }
        // something that is not the relay's own shape is never rewritten
        let odd = vec![OsString::from("--settings"), OsString::from("not json")];
        assert_eq!(with_hooks(odd.clone(), "claude", true, &on), odd);
    }
}
