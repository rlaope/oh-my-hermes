//! What a TERMINALS Claude Code or Codex is doing, from what the CLI itself says (BOUNDARY rule 58). Two sources are
//! read here; the page lays them over its own two (the screen's dialogs and the output's work signal) in one pure
//! resolver (`src/sessions/agentState.ts`). Ideas from 2rami/kasaterm (MIT), code written fresh.
//!
//! 1. Claude Code's own list of its running sessions: `claude agents --json`, one fixed argv with nothing on stdin and
//!    a short timeout, in the Claude home the row's session uses (the account picked in Settings › Accounts, through
//!    the same account variable the session started with). One run per Claude home per [`LIST_KEEP`] at most, shared
//!    by every row. Each entry gives `sessionId`, `pid`, `status` (`busy` / `waiting` / `idle`) and, on newer
//!    versions, `waitingFor` (`permission`, ...). A row takes the entry of the conversation it holds, else the entry
//!    whose pid is in its terminal's foreground process tree. A missing CLI, one too old to know `agents`, an exit
//!    code, a timeout or output that is not that list: the source is absent. A run that hangs, or leaves a process
//!    holding its output open, is stopped with everything it started and never waited on ([`run_list`]), so one stuck
//!    `claude` cannot hold up the next ask; one run per home at a time.
//! 2. The tail of the row's own conversation file (rule 30's files, found by name in the same home): Claude Code's
//!    transcript or Codex's rollout. It is read only when its size or modification time changed since the last read,
//!    in widening windows ([`TAIL_WINDOWS`]) because current Claude Code appends a ~60 KB snapshot after a turn, so a
//!    32 KB tail can hold no conversation line at all.
//!
//! Nothing is written to those files and nothing is sent anywhere. What leaves the shell: a status word and the wait
//! kind of source 1, and of source 2 the turn's state, an error's kind and its text (at most [`REASON_MAX`]
//! characters, so a limit's reset time survives), whether a question waits, the model name and the file's mtime.
//!
//! When the page asks for them (`Ask::edits`, Settings › Terminal "Same-file edit warning", rule 64), the
//! same lines of the same window also give the files the CLI edited, as paths and times only ([`claude_edits`],
//! [`codex_edits`]): the page compares them across rows (`src/sessions/editOverlap.ts`). Nothing more is read for
//! them, and with the setting off none is taken.
use std::collections::HashMap;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::sessions::is_uuid;

/// How long one `claude agents --json` answer is used for every row of its Claude home.
pub const LIST_KEEP: Duration = Duration::from_secs(4);
/// How long it may take before it is stopped and the source counts as absent.
pub const LIST_TIMEOUT: Duration = Duration::from_secs(3);
/// Its output is read up to this size; more is not a list of sessions.
const LIST_MAX: u64 = 1024 * 1024;
/// The tail windows of a conversation file, tried in turn until one holds a line that decides.
pub const TAIL_WINDOWS: [u64; 3] = [32 * 1024, 256 * 1024, 2 * 1024 * 1024];
/// Characters of an error's text kept: "You've hit your weekly limit · resets Nov 18, 9pm (Asia/Seoul)" ends on the
/// reset time.
pub const REASON_MAX: usize = 120;
/// A conversation file not found is looked for again only after this long (the CLI writes it with the first turn).
const MISS_WAIT: Duration = Duration::from_secs(10);
/// Rows one ask may name.
const ASKS_MAX: usize = 64;
/// Edited files one tail gives, the latest (the page keeps as many per row, rule 64).
pub const EDITS_MAX: usize = 32;
/// Characters of an edited file's path; a longer one is not taken.
pub const EDIT_PATH_MAX: usize = 1024;
/// The lines of a Codex patch that name a file it writes: changed, added, deleted, or the new name of a moved one.
const PATCH_FILE_LINES: [&str; 4] = ["*** Update File: ", "*** Add File: ", "*** Delete File: ", "*** Move to: "];

// ---- source 1: `claude agents --json` ----------------------------------------------------------------------------

/// One interactive session in Claude Code's list.
#[derive(Debug, Clone, PartialEq)]
pub struct Listed {
    pub session_id: String,
    pub pid: Option<u32>,
    /// `busy`, `waiting` or `idle`.
    pub status: &'static str,
    /// What a waiting session waits for, as Claude Code names it (`permission`, ...): a short lowercase word only.
    pub waiting_for: Option<String>,
}

/// The interactive sessions in `out`, the output of `claude agents --json` (a JSON array, or an object holding it
/// as `agents`); `None` when it is not that. An entry that is not interactive (a background agent has no pid and no
/// terminal), has no UUID `sessionId`, or a status other than the three known is left out. A `waitingFor` is kept
/// only as a short word of lowercase letters, `_` and `-`.
pub fn parse_list(out: &[u8]) -> Option<Vec<Listed>> {
    let v: Value = serde_json::from_slice(out).ok()?;
    let rows = v.as_array().or_else(|| v.get("agents").and_then(Value::as_array))?;
    let word = |s: &str| !s.is_empty() && s.len() <= 32 && s.bytes().all(|b| b.is_ascii_lowercase() || b == b'_' || b == b'-');
    Some(
        rows.iter()
            .filter_map(|r| {
                if r.get("kind").and_then(Value::as_str).is_some_and(|k| k != "interactive") {
                    return None;
                }
                let id = r.get("sessionId")?.as_str().filter(|s| is_uuid(s))?.to_ascii_lowercase();
                let status = match r.get("status")?.as_str()? {
                    "busy" => "busy",
                    "waiting" => "waiting",
                    "idle" => "idle",
                    _ => return None,
                };
                let pid = r.get("pid").and_then(Value::as_u64).and_then(|p| u32::try_from(p).ok());
                let waiting_for = r.get("waitingFor").and_then(Value::as_str).filter(|s| word(s)).map(str::to_string);
                Some(Listed { session_id: id, pid, status, waiting_for })
            })
            .collect(),
    )
}

/// The entry for a row: the one of the conversation it holds, else the first whose pid is in `tree` (its terminal's
/// foreground process and the processes under it).
pub fn pick<'a>(list: &'a [Listed], conversation: Option<&str>, tree: &[u32]) -> Option<&'a Listed> {
    if let Some(id) = conversation {
        if let Some(l) = list.iter().find(|l| l.session_id.eq_ignore_ascii_case(id)) {
            return Some(l);
        }
    }
    list.iter().find(|l| l.pid.is_some_and(|p| tree.contains(&p)))
}

/// Run `claude agents --json` once: `argv` is the allow-listed `claude` as sessions.rs resolves it, `path` the PATH a
/// session of it gets, `env` the row's account variable. stdin is empty, stderr dropped. Its output is read on a thread
/// of its own and taken through a channel, so nothing here waits on the pipe itself: past [`LIST_TIMEOUT`], or when it
/// ended but something it started still holds its output open (a shim's `node`, a helper), every process it started is
/// stopped (`ProcessTree`: its own process group on unix, a Job Object on Windows) and the source counts as absent; the
/// reading thread ends with the pipe. `None` for any failure.
fn run_list(argv: &[std::ffi::OsString], path: &std::ffi::OsStr, env: &[(String, String)]) -> Option<Vec<Listed>> {
    crate::session_end::may_start().ok()?; // nothing new starts while omher is quitting (session_end.rs)
    let (exe, rest) = argv.split_first()?;
    let mut cmd = Command::new(exe);
    cmd.args(rest).arg("agents").arg("--json").stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).env("PATH", path);
    for (k, v) in env {
        cmd.env(k, v);
    }
    crate::bridge::no_console_window(&mut cmd);
    crate::appimage::host_env(&mut cmd);
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0); // its own group, so a stop reaches what it started too
    }
    let mut child = cmd.spawn().ok()?;
    let tree = crate::sessions::ProcessTree::adopt(&child);
    let stop = |child: &mut std::process::Child| {
        if let Some(t) = &tree {
            t.kill();
        }
        let _ = child.kill();
        let _ = child.wait();
    };
    let so = child.stdout.take();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut b = Vec::new();
        if let Some(so) = so {
            let _ = so.take(LIST_MAX).read_to_end(&mut b);
        }
        let _ = tx.send(b);
    });
    let start = Instant::now();
    let ok = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st.success(),
            Ok(None) if start.elapsed() >= LIST_TIMEOUT => {
                stop(&mut child);
                return None;
            }
            Ok(None) => std::thread::sleep(Duration::from_millis(20)),
            Err(_) => {
                stop(&mut child);
                return None;
            }
        }
    };
    // its output to the end, within what is left of the timeout (a moment at least); the end never comes while a
    // process it left behind holds the pipe, which is then stopped and never waited on
    let left = LIST_TIMEOUT.saturating_sub(start.elapsed()).max(Duration::from_millis(200));
    let Ok(out) = rx.recv_timeout(left) else {
        stop(&mut child);
        return None;
    };
    if !ok {
        return None;
    }
    parse_list(&out)
}

// ---- source 2: the conversation file's tail ----------------------------------------------------------------------

/// What the end of a conversation file says.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Tail {
    /// The last line that decides: `open` (a turn runs), `done` (it completed) or `stopped` (interrupted, aborted, or
    /// ended on an error); none when the windows held no such line.
    pub turn: Option<&'static str>,
    /// The latest API error not followed by a message the person typed.
    pub error: Option<TailError>,
    /// The CLI retries a failed request right now (Claude Code's `api_error` retry note after the last decisive line,
    /// Codex's `stream_error`).
    pub retrying: bool,
    /// A question to the person is open (Claude Code's `AskUserQuestion`, Codex's `request_user_input`).
    pub question: bool,
    /// The model of the latest real answer (Claude Code's assistant lines, Codex's `turn_context`).
    pub model: Option<String>,
    /// The file's modification time, ms since the epoch.
    pub changed_at: f64,
    /// The files the CLI edited in the window read, only when asked: the latest [`EDITS_MAX`], newest first.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub edits: Vec<Edited>,
}

/// One file the CLI edited: its path as the CLI wrote it (absolute for Claude Code, often relative to the folder for
/// Codex; the page resolves it) and when the edit's result came, ms since the epoch. Never what was written.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Edited {
    pub path: String,
    pub at: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct TailError {
    /// `limit`, `auth`, `transient` (overloaded, unreachable, a dropped stream) or `other`.
    pub kind: &'static str,
    /// What the CLI said, one line, at most [`REASON_MAX`] characters.
    pub text: String,
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

fn flag(v: &Value, k: &str) -> bool {
    v.get(k).and_then(Value::as_bool) == Some(true)
}

/// One line, at most [`REASON_MAX`] characters (no ellipsis: the reset time is the end that matters and is kept).
fn reason(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(REASON_MAX).collect()
}

/// The text of a Claude Code line's content: a string, or its text blocks joined.
fn content_text(c: &Value) -> String {
    match c {
        Value::String(t) => t.clone(),
        Value::Array(parts) => parts.iter().filter(|p| s(p, "type") == "text").map(|p| s(p, "text")).collect::<Vec<_>>().join("\n"),
        _ => String::new(),
    }
}

/// Claude Code's error kinds (`error` on an `isApiErrorMessage` line) as the four the page knows.
fn claude_error_kind(e: &str) -> &'static str {
    match e {
        "rate_limit" => "limit",
        "authentication_failed" | "oauth_org_not_allowed" | "billing_error" => "auth",
        "server_error" | "overloaded" | "network_error" | "timeout" => "transient",
        _ => "other",
    }
}

/// What the end of a Claude Code transcript says, from its whole lines (oldest first). The last line that decides:
/// an assistant line whose `stop_reason` is `tool_use` or absent opens the turn (an open `AskUserQuestion` call in it is
/// a question), `end_turn` completes it, any other ends it (`stopped`), and an `isApiErrorMessage` line ends it on its
/// error; a user line opens it, except Claude Code's `[Request interrupted` marker, which stops it. Meta lines,
/// subagent (`isSidechain`) lines and the harness's own blocks (`<command-name>`, `<local-command-stdout>`) never
/// decide. The error stays until a message the person typed comes after it (past_chats.rs `claude_user_text`: a turn
/// the CLI or another agent put in the person's place does not clear it).
pub fn claude_tail(lines: &[Value]) -> Tail {
    let mut t = Tail::default();
    let mut typed_after = false;
    let mut decided = false;
    for v in lines.iter().rev() {
        let kind = s(v, "type");
        if flag(v, "isSidechain") {
            continue;
        }
        if kind == "system" && s(v, "subtype") == "api_error" && !decided {
            t.retrying = true;
            continue;
        }
        if kind != "assistant" && kind != "user" {
            continue;
        }
        let m = &v["message"];
        if kind == "user" {
            if flag(v, "isMeta") {
                continue;
            }
            if crate::past_chats::claude_user_text(v).is_some() {
                typed_after = true;
            }
            let text = content_text(&m["content"]);
            if text.contains("<command-name>") || text.contains("<local-command-stdout>") {
                continue;
            }
            if !decided {
                decided = true;
                t.turn = Some(if text.trim_start().starts_with("[Request interrupted") { "stopped" } else { "open" });
            }
        } else {
            let model = s(m, "model");
            if t.model.is_none() && !model.is_empty() && !model.starts_with('<') {
                t.model = Some(model.chars().take(80).collect());
            }
            if flag(v, "isApiErrorMessage") {
                if t.error.is_none() && !typed_after {
                    t.error = Some(TailError { kind: claude_error_kind(s(v, "error")), text: reason(&content_text(&m["content"])) });
                }
                if !decided {
                    decided = true;
                    t.turn = Some("stopped");
                }
            } else if !decided {
                decided = true;
                t.turn = Some(match m.get("stop_reason").and_then(Value::as_str) {
                    None | Some("tool_use") => {
                        let asks = m["content"].as_array().is_some_and(|c| c.iter().any(|p| s(p, "type") == "tool_use" && s(p, "name") == "AskUserQuestion"));
                        t.question = asks;
                        "open"
                    }
                    Some("end_turn") => "done",
                    Some(_) => "stopped",
                });
            }
        }
    }
    if t.turn != Some("open") {
        t.retrying = false;
    }
    t
}

/// The four kinds for a Codex error message, by its words.
fn codex_error_kind(text: &str) -> &'static str {
    let l = text.to_ascii_lowercase();
    if l.contains("usage limit") || l.contains("rate limit") || l.contains("credit") || l.contains("quota") {
        "limit"
    } else if l.contains("log in") || l.contains("login") || l.contains("sign in") || l.contains("unauthorized") || l.contains("401") {
        "auth"
    } else if l.contains("reconnect") || l.contains("disconnect") || l.contains("stream") || l.contains("overload") || l.contains("timed out") {
        "transient"
    } else {
        "other"
    }
}

/// What the end of a Codex rollout says, from its whole lines (oldest first). The last event that decides:
/// `task_started` opens the turn, `task_complete` completes it, `turn_aborted` or a fresh `session_meta` stops it;
/// with none of those, any other event or item opens it (Codex is working). An `error` or `task_failed` event after
/// the last message the person typed is the error; a `stream_error` after the last decisive event is a retry. A
/// `request_user_input` call with no output yet, no abort and no message the person typed after it is a question.
pub fn codex_tail(lines: &[Value]) -> Tail {
    let mut t = Tail::default();
    let mut asked: Vec<String> = Vec::new();
    let mut activity = false;
    for v in lines {
        let p = &v["payload"];
        let (kind, sub) = (s(v, "type"), s(p, "type"));
        match (kind, sub) {
            ("event_msg", "task_started") => {
                t.turn = Some("open");
                t.retrying = false;
            }
            ("event_msg", "task_complete") => {
                t.turn = Some("done");
                t.retrying = false;
                asked.clear();
            }
            ("event_msg", "turn_aborted") | ("session_meta", _) => {
                t.turn = Some("stopped");
                t.retrying = false;
                asked.clear();
            }
            ("event_msg", "error" | "task_failed") => {
                let text = s(p, "message");
                t.error = Some(TailError { kind: codex_error_kind(text), text: reason(if text.is_empty() { sub } else { text }) });
            }
            ("event_msg", "stream_error") => t.retrying = true,
            ("turn_context", _) => {
                let m = s(p, "model");
                if !m.is_empty() {
                    t.model = Some(m.chars().take(80).collect());
                }
            }
            ("response_item", "function_call") => {
                let name = s(p, "name").rsplit('.').next().unwrap_or("");
                let id = s(p, "call_id");
                if name == "request_user_input" && !id.is_empty() && !asked.iter().any(|a| a == id) {
                    asked.push(id.to_string());
                }
            }
            ("response_item", "function_call_output") => asked.retain(|a| a != s(p, "call_id")),
            _ => {}
        }
        if crate::past_chats::codex_user_text(v).is_some() {
            t.error = None;
            asked.clear();
        }
        if matches!(kind, "response_item" | "event_msg") && !matches!(sub, "token_count" | "thread_settings_applied") {
            activity = true;
        }
    }
    if t.turn.is_none() && activity {
        t.turn = Some("open");
    }
    t.question = !asked.is_empty();
    t
}

/// A path an edit names, as it may leave the shell: one line, at most [`EDIT_PATH_MAX`] characters, with no control
/// character, no line or paragraph separator (U+2028, U+2029) and no bidi control (U+202A to U+202E, U+2066 to
/// U+2069), which could break the hover's lines or turn the name around; anything else is not taken.
fn edit_path(p: &str) -> Option<String> {
    let p = p.trim();
    let bad = |c: char| c.is_control() || matches!(c, '\u{2028}' | '\u{2029}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}');
    (!p.is_empty() && p.chars().count() <= EDIT_PATH_MAX && !p.chars().any(bad)).then(|| p.to_string())
}

/// A line's own `timestamp` (`2026-11-29T10:00:00.000Z`), ms since the epoch.
fn line_ms(v: &Value) -> Option<f64> {
    crate::past_chats::iso_secs(s(v, "timestamp")).map(|t| t * 1000.0)
}

/// `edits` with one entry per path (its latest time), newest first, at most [`EDITS_MAX`].
fn latest(mut edits: Vec<Edited>) -> Vec<Edited> {
    edits.sort_by(|a, b| b.at.total_cmp(&a.at));
    let mut seen = std::collections::HashSet::new();
    edits.into_iter().filter(|e| seen.insert(e.path.clone())).take(EDITS_MAX).collect()
}

/// The files a Claude Code transcript's lines (oldest first) say were edited: an assistant line's `tool_use` of
/// `Edit`, `Write` or `MultiEdit` (its `file_path`) or `NotebookEdit` (its `notebook_path`), taken only once a later
/// line in these lines carries its `tool_result` without `is_error` (a refused or failed edit changed nothing; a call
/// still waiting on an approval has not edited yet), at that result line's time. Any other tool (a read, a search, a
/// shell command), a path in a tool's result and a path in anyone's words are never taken.
pub fn claude_edits(lines: &[Value]) -> Vec<Edited> {
    let mut calls: HashMap<String, String> = HashMap::new();
    let mut out = Vec::new();
    for v in lines {
        let Some(parts) = v["message"]["content"].as_array() else { continue };
        match s(v, "type") {
            "assistant" => {
                for p in parts.iter().filter(|p| s(p, "type") == "tool_use") {
                    let key = match s(p, "name") {
                        "Edit" | "Write" | "MultiEdit" => "file_path",
                        "NotebookEdit" => "notebook_path",
                        _ => continue,
                    };
                    if let Some(path) = edit_path(s(&p["input"], key)).filter(|_| !s(p, "id").is_empty()) {
                        calls.insert(s(p, "id").to_string(), path);
                    }
                }
            }
            "user" => {
                for p in parts.iter().filter(|p| s(p, "type") == "tool_result") {
                    let Some(path) = calls.remove(s(p, "tool_use_id")) else { continue };
                    if let (false, Some(at)) = (flag(p, "is_error"), line_ms(v)) {
                        out.push(Edited { path, at });
                    }
                }
            }
            _ => {}
        }
    }
    latest(out)
}

/// The patch of a Codex call, when it is `apply_patch`: the patch tool's own call (`custom_tool_call` `input`, or a
/// `function_call` whose arguments hold `input`), or the shell tool given exactly `["apply_patch", <patch>]` as its
/// command (Codex runs that as its patch tool). Any other command, a script that calls `apply_patch` among them, is a
/// shell command and not taken.
fn codex_patch(p: &Value) -> Option<String> {
    let name = s(p, "name");
    if s(p, "type") == "custom_tool_call" {
        return (name == "apply_patch").then(|| s(p, "input").to_string());
    }
    let args: Value = serde_json::from_str(s(p, "arguments")).ok()?;
    if name == "apply_patch" {
        return args.get("input").and_then(Value::as_str).map(str::to_string);
    }
    match args.get("command")?.as_array()?.as_slice() {
        [prog, patch] if prog.as_str() == Some("apply_patch") => patch.as_str().map(str::to_string),
        _ => None,
    }
}

/// The files a patch names on its file lines ([`PATCH_FILE_LINES`]); none when it is not a patch.
fn patch_paths(patch: &str) -> Vec<String> {
    if !patch.trim_start().starts_with("*** Begin Patch") {
        return Vec::new();
    }
    patch.lines().filter_map(|l| PATCH_FILE_LINES.iter().find_map(|h| l.strip_prefix(h)).and_then(edit_path)).collect()
}

/// Whether a Codex call's output says the patch applied: `success: true`, an exit code of 0, or Codex's own "Success.
/// Updated the following files" (the output as text, or the `output` of the JSON it is). Anything else (a failed
/// check, a refusal, words omher does not know) is no edit.
fn codex_output_ok(o: &Value) -> bool {
    let text = match o {
        Value::Object(_) => {
            if let Some(ok) = o.get("success").and_then(Value::as_bool) {
                return ok;
            }
            s(o, "content").to_string()
        }
        Value::String(t) => t.clone(),
        _ => return false,
    };
    let applied = |t: &str| t.contains("Success. Updated the following files");
    match serde_json::from_str::<Value>(&text) {
        Ok(j) if j.is_object() => j["metadata"]["exit_code"].as_i64().map_or_else(|| applied(s(&j, "output")), |c| c == 0),
        _ => applied(&text),
    }
}

/// The files a Codex rollout's lines (oldest first) say were edited: those an `apply_patch` call ([`codex_patch`])
/// names, taken only once a later line in these lines carries its output and that output says it applied
/// ([`codex_output_ok`]), at that output line's time. A read, a search, any other shell command and a path in an output
/// or in anyone's words are never taken.
pub fn codex_edits(lines: &[Value]) -> Vec<Edited> {
    let mut calls: HashMap<String, Vec<String>> = HashMap::new();
    let mut out = Vec::new();
    for v in lines.iter().filter(|v| s(v, "type") == "response_item") {
        let p = &v["payload"];
        let id = s(p, "call_id");
        match s(p, "type") {
            "custom_tool_call" | "function_call" if !id.is_empty() => {
                let paths = codex_patch(p).map(|x| patch_paths(&x)).unwrap_or_default();
                if !paths.is_empty() {
                    calls.insert(id.to_string(), paths);
                }
            }
            "custom_tool_call_output" | "function_call_output" => {
                let Some(paths) = calls.remove(id) else { continue };
                if let (true, Some(at)) = (codex_output_ok(&p["output"]), line_ms(v)) {
                    out.extend(paths.into_iter().map(|path| Edited { path, at }));
                }
            }
            _ => {}
        }
    }
    latest(out)
}

/// Whether `t` holds a line that decides (a wider window is read when it does not).
fn decides(t: &Tail) -> bool {
    t.turn.is_some()
}

/// The whole lines of the last `len` bytes of `f` (`size` long), parsed; a line cut by the window's start is dropped.
fn tail_lines(f: &mut File, size: u64, len: u64) -> Vec<Value> {
    let start = size.saturating_sub(len);
    if f.seek(SeekFrom::Start(start)).is_err() {
        return Vec::new();
    }
    let mut buf = Vec::new();
    if f.take(size - start).read_to_end(&mut buf).is_err() {
        return Vec::new();
    }
    let mut parts: Vec<&[u8]> = buf.split(|b| *b == b'\n').collect();
    if start > 0 && !parts.is_empty() {
        parts.remove(0);
    }
    parts.into_iter().filter(|l| !l.is_empty()).filter_map(|l| serde_json::from_slice(l).ok()).collect()
}

/// Read `path`'s tail for `agent`, widening the window until a line decides (or the file is read up to its largest
/// window). The path was looked at before, but something can stand there now: it is opened read-only and, on unix,
/// without blocking (a FIFO put in its place is not waited on) and without following a link (`O_NOFOLLOW`: a link put
/// in its place after the look by path cannot lead outside the home), and read only when the open handle is a regular
/// file. With `edits` the same lines of the window also give the files edited ([`claude_edits`], [`codex_edits`]);
/// without it none is taken.
pub fn read_tail(path: &Path, agent: &str, edits: bool) -> Option<Tail> {
    let mut open = File::options();
    open.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        open.custom_flags(libc::O_NONBLOCK | libc::O_NOFOLLOW);
    }
    let mut f = open.open(path).ok()?;
    let meta = f.metadata().ok().filter(|m| m.is_file())?;
    let size = meta.len();
    let changed_at = meta.modified().ok().and_then(|t| t.duration_since(UNIX_EPOCH).ok()).map(|d| d.as_secs_f64() * 1000.0).unwrap_or(0.0);
    let mut out = Tail { changed_at, ..Tail::default() };
    for w in TAIL_WINDOWS {
        let lines = tail_lines(&mut f, size, w);
        let mut t = if agent == "codex" { codex_tail(&lines) } else { claude_tail(&lines) };
        t.changed_at = changed_at;
        if edits {
            t.edits = if agent == "codex" { codex_edits(&lines) } else { claude_edits(&lines) };
        }
        out = t;
        if decides(&out) || w >= size {
            break;
        }
    }
    Some(out)
}

/// The file of `agent`'s conversation `id` in CLI home `root`, by name as rule 30's `conversation_state` looks for
/// it, but only a real file (not a link) inside the home once resolved: `<root>/projects/*/<id>.jsonl`, or the
/// newest-dated `rollout-*-<id>.jsonl` under `<root>/sessions/YYYY/MM/DD`.
pub fn find_file(root: &Path, agent: &str, id: &str) -> Option<PathBuf> {
    if !is_uuid(id) {
        return None;
    }
    let found = match agent {
        "claude" => {
            let name = format!("{id}.jsonl");
            std::fs::read_dir(root.join("projects")).ok()?.flatten().map(|e| e.path().join(&name)).find(|p| p.is_file())
        }
        "codex" => {
            let suffix = format!("-{id}.jsonl");
            let named = |p: &Path| p.file_name().and_then(|x| x.to_str()).is_some_and(|x| x.starts_with("rollout-") && x.ends_with(&suffix));
            newest_first(&root.join("sessions"), 3, &named)
        }
        _ => None,
    }?;
    crate::past_chats::inside(root, &found)
}

/// The first file `want` takes, `depth` folder levels under `dir`, walking folder names newest (largest) first.
fn newest_first(dir: &Path, depth: u32, want: &dyn Fn(&Path) -> bool) -> Option<PathBuf> {
    let mut entries: Vec<PathBuf> = std::fs::read_dir(dir).ok()?.flatten().map(|e| e.path()).collect();
    entries.sort();
    entries.reverse();
    for p in entries {
        if depth == 0 {
            if want(&p) {
                return Some(p);
            }
        } else if std::fs::symlink_metadata(&p).map(|m| m.is_dir()).unwrap_or(false) {
            if let Some(f) = newest_first(&p, depth - 1, want) {
                return Some(f);
            }
        }
    }
    None
}

// ---- the shared reader -------------------------------------------------------------------------------------------

/// One row the page asks about.
#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Ask {
    /// The row's terminal (its pty id).
    pub pty: u32,
    /// The CLI in its front: `claude` or `codex`.
    pub agent: String,
    /// The conversation the row holds, when it knows it.
    #[serde(default)]
    pub conversation: Option<String>,
    /// Whether Claude Code's list may be asked (the page says no while it is hidden with nothing to show).
    #[serde(default)]
    pub list: bool,
    /// Whether the tail also gives the files edited (Settings › Terminal, rule 64; off: none is taken).
    #[serde(default)]
    pub edits: bool,
    /// Whether the row's Claude Code hook record is read (Settings › Terminal "Claude Code hooks", rule 66; off: none
    /// is read).
    #[serde(default)]
    pub hooks: bool,
}

/// What the shell found for one row.
#[derive(Debug, Clone, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Facts {
    pub pty: u32,
    /// Claude Code's list answered and holds this row's session: its status.
    pub status: Option<&'static str>,
    pub waiting_for: Option<String>,
    /// The conversation file's tail, when the row's conversation and its file are known.
    pub tail: Option<Tail>,
    /// When the list that gave `status` ran (ms since the epoch), only when the hook record is asked for too: it may
    /// be up to [`LIST_KEEP`] older than the ask, and the page weighs a hook reading against it (rule 66).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub list_at: Option<f64>,
    /// The latest hook event of the row's conversation (claude_hooks.rs, rule 66), only when asked (`Ask::hooks`).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub hook: Option<crate::claude_hooks::Hook>,
    /// Latest OSC 7501 open status event observed in this PTY's output stream (`osc7501.rs`).
    #[serde(skip_serializing_if = "Option::is_none")]
    pub osc_state: Option<crate::osc7501::Osc7501Event>,
}

/// A row's live terminal as sessions.rs knows it: the CLI home its account uses, its foreground process tree.
pub struct RowSeen {
    pub home: PathBuf,
    pub account_env: Vec<(String, String)>,
    pub tree: Vec<u32>,
}

#[derive(Default)]
struct Memo {
    /// Claude home -> when its list was read and what it said (`None`: absent).
    lists: HashMap<PathBuf, (Instant, Option<Arc<Vec<Listed>>>)>,
    /// (home, agent, id, edits asked) -> the file found, its size and mtime when last read, and what it said.
    files: HashMap<(PathBuf, String), FileMemo>,
    /// Claude homes whose list runs now: a second ask meanwhile takes the last answer instead of starting another.
    running: std::collections::HashSet<PathBuf>,
}

enum FileMemo {
    Found { path: PathBuf, size: u64, mtime: SystemTime, tail: Option<Tail> },
    Missing(Instant),
}

fn memo() -> &'static Mutex<Memo> {
    static M: OnceLock<Mutex<Memo>> = OnceLock::new();
    M.get_or_init(Mutex::default)
}

/// Claude Code's list for home `home` (cached for [`LIST_KEEP`]), run with the row's account variable. One run per
/// home at a time: an ask while it runs takes the last answer.
fn list_for(home: &Path, env: &[(String, String)]) -> Option<Arc<Vec<Listed>>> {
    list_with(home, || crate::sessions::launch_for("claude").ok().and_then(|(argv, path)| run_list(&argv, &path, env)))
}

/// Claude Code's own list for Claude home `home`, run now, not from the memo (rule 70: the row being moved and the
/// conversation it names are checked against what Claude Code says at that moment); None when it could not be run or
/// did not answer within [`LIST_TIMEOUT`]. Its answer is kept in the memo for the poll too.
pub fn list_now(home: &Path, env: &[(String, String)]) -> Option<Vec<Listed>> {
    let got = crate::sessions::launch_for("claude").ok().and_then(|(argv, path)| run_list(&argv, &path, env));
    let mut m = memo().lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    m.lists.insert(home.to_path_buf(), (Instant::now(), got.clone().map(Arc::new)));
    got
}

/// Marks a Claude home's list as running until dropped: a run that panics still leaves the home free, so its list is
/// asked again next time instead of never.
struct Running<'a>(Option<&'a Path>);

impl Drop for Running<'_> {
    fn drop(&mut self) {
        if let Some(home) = self.0.take() {
            memo().lock().unwrap_or_else(std::sync::PoisonError::into_inner).running.remove(home);
        }
    }
}

/// [`list_for`] with the run itself passed in (a test's stands in for `claude agents --json`).
fn list_with(home: &Path, run: impl FnOnce() -> Option<Vec<Listed>>) -> Option<Arc<Vec<Listed>>> {
    {
        let mut m = memo().lock().unwrap();
        let last = m.lists.get(home).map(|(at, got)| (at.elapsed() < LIST_KEEP, got.clone()));
        if let Some((true, got)) = last {
            return got;
        }
        if m.running.contains(home) {
            return last.and_then(|(_, got)| got);
        }
        m.running.insert(home.to_path_buf());
    }
    let mut running = Running(Some(home));
    let got = run().map(Arc::new);
    let mut m = memo().lock().unwrap();
    m.running.remove(home);
    // cleared here, with the answer stored under the same lock: the guard has nothing left to do
    running.0 = None;
    m.lists.retain(|_, (at, _)| at.elapsed() < LIST_KEEP * 4);
    m.lists.insert(home.to_path_buf(), (Instant::now(), got.clone()));
    got
}

/// When Claude home `home`'s list held in the memo was read, in ms since the epoch.
fn listed_at(home: &Path) -> Option<f64> {
    let m = memo().lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let (at, _) = m.lists.get(home)?;
    let now = SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_secs_f64() * 1000.0;
    Some(now - at.elapsed().as_secs_f64() * 1000.0)
}

/// The tail of `agent`'s conversation `id` in `home`, read again only when the file's size or mtime changed (or the
/// edits are asked for where they were not, and the other way).
fn tail_for(home: &Path, agent: &str, id: &str, edits: bool) -> Option<Tail> {
    let key = (home.to_path_buf(), format!("{agent}:{}:{}", id.to_ascii_lowercase(), u8::from(edits)));
    let cached = memo().lock().unwrap().files.get(&key).map(|f| match f {
        FileMemo::Found { path, size, mtime, tail } => Ok((path.clone(), *size, *mtime, tail.clone())),
        FileMemo::Missing(at) => Err(*at),
    });
    let path = match cached {
        Some(Err(at)) if at.elapsed() < MISS_WAIT => return None,
        Some(Ok((path, size, mtime, tail))) => {
            // stat before read: an unchanged file says what it said
            match std::fs::symlink_metadata(&path) {
                Ok(m) if m.is_file() && m.len() == size && m.modified().ok() == Some(mtime) => return tail,
                Ok(m) if m.is_file() => Some(path),
                _ => None,
            }
        }
        _ => None,
    };
    let Some(path) = path.or_else(|| find_file(home, agent, id)) else {
        memo().lock().unwrap().files.insert(key, FileMemo::Missing(Instant::now()));
        return None;
    };
    let meta = std::fs::metadata(&path).ok()?;
    let tail = read_tail(&path, agent, edits);
    let mut m = memo().lock().unwrap();
    if m.files.len() > ASKS_MAX * 4 {
        m.files.clear();
    }
    m.files.insert(key, FileMemo::Found { path, size: meta.len(), mtime: meta.modified().unwrap_or(UNIX_EPOCH), tail: tail.clone() });
    tail
}

/// Attach a live OSC 7501 status event to a row's [`Facts`]. When the CLI's own sources gave no
/// status yet, fill `status` from the OSC 7501 mapping (`working` -> `busy`, `blocked` -> `waiting`,
/// `done`/`idle` -> `idle`) so any agent or script lights up terminal badges natively.
pub fn apply_osc7501(facts: &mut Facts, ev: Option<crate::osc7501::Osc7501Event>) {
    let Some(ev) = ev else { return };
    if ev.clear {
        facts.osc_state = None;
        return;
    }
    if facts.status.is_none() {
        facts.status = match ev.state {
            crate::osc7501::Status::Working => Some("busy"),
            crate::osc7501::Status::Waiting => Some("waiting"),
            crate::osc7501::Status::Done | crate::osc7501::Status::Idle => Some("idle"),
            crate::osc7501::Status::Error => None,
        };
        if facts.waiting_for.is_none() && ev.state == crate::osc7501::Status::Waiting {
            facts.waiting_for = ev.kind.clone();
        }
    }
    facts.osc_state = Some(ev);
}

/// What the shell knows for each asked row; `seen` gives a row's live terminal (none: ended or unknown, so nothing is
/// read for it).
pub fn facts(asks: &[Ask], seen: &dyn Fn(&Ask) -> Option<RowSeen>) -> Vec<Facts> {
    facts_with(asks, seen, &crate::claude_hooks::read_for)
}

/// [`facts`] with the hook record reader passed in (a test's stands in for `~/.omher/hooks/claude`).
fn facts_with(asks: &[Ask], seen: &dyn Fn(&Ask) -> Option<RowSeen>, hook: &dyn Fn(&str) -> Option<crate::claude_hooks::Hook>) -> Vec<Facts> {
    asks.iter()
        .take(ASKS_MAX)
        .filter(|a| a.agent == "claude" || a.agent == "codex")
        .map(|a| {
            let mut out = Facts { pty: a.pty, ..Facts::default() };
            let Some(row) = seen(a) else { return out };
            let conv = a.conversation.as_deref().filter(|c| is_uuid(c));
            if a.agent == "claude" && a.list {
                if let Some(list) = list_for(&row.home, &row.account_env) {
                    if let Some(l) = pick(&list, conv, &row.tree) {
                        out.status = Some(l.status);
                        out.waiting_for = l.waiting_for.clone();
                        if a.hooks {
                            out.list_at = listed_at(&row.home);
                        }
                    }
                }
            }
            if let Some(id) = conv {
                out.tail = tail_for(&row.home, &a.agent, id, a.edits);
                if a.agent == "claude" && a.hooks {
                    out.hook = hook(id);
                }
            }
            out
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// Recorded from Claude Code 2.1.332 on macOS (paths, names and pids replaced): no `waitingFor` field at all.
    const RECORDED: &str = include_str!("agent_state_fixtures/agents-2.1.332.json");
    /// The newer shape with `waitingFor`, written from the recorded one (no such version was at hand to record).
    const NEWER: &str = include_str!("agent_state_fixtures/agents-waiting-for.json");

    fn lines(v: &[Value]) -> Vec<Value> {
        v.to_vec()
    }

    #[test]
    fn reads_claude_codes_list_as_recorded() {
        let got = parse_list(RECORDED.as_bytes()).unwrap();
        // the background agent (no pid, `state` instead of `status`) is left out
        assert_eq!(got.len(), 2, "{got:?}");
        assert_eq!((got[0].status, got[0].pid, got[0].waiting_for.as_deref()), ("busy", Some(41001), None));
        assert_eq!(got[1].session_id, "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee");
        // the same list under `agents`
        let wrapped = format!("{{\"agents\":{RECORDED}}}");
        assert_eq!(parse_list(wrapped.as_bytes()).unwrap(), got);
    }

    #[test]
    fn the_newer_list_names_what_a_wait_is_for() {
        let got = parse_list(NEWER.as_bytes()).unwrap();
        // a status omher does not know (`shell`) is left out
        assert_eq!(got.len(), 3, "{got:?}");
        assert_eq!((got[1].status, got[1].waiting_for.as_deref()), ("waiting", Some("permission")));
        assert_eq!((got[2].status, got[2].waiting_for.as_deref()), ("idle", None));
        assert!(got.iter().all(|l| is_uuid(&l.session_id)));
    }

    #[test]
    fn anything_but_the_list_is_no_list() {
        assert_eq!(parse_list(b"error: unknown command 'agents'"), None);
        assert_eq!(parse_list(b"{\"ok\":true}"), None);
        assert_eq!(parse_list(b"[]"), Some(vec![]));
        // a waitingFor that is not a short word is dropped, the entry kept
        let odd = br#"[{"pid":1,"kind":"interactive","sessionId":"11111111-2222-4333-8444-555555555555","status":"waiting","waitingFor":"Run rm -rf /?"}]"#;
        assert_eq!(parse_list(odd).unwrap()[0].waiting_for, None);
    }

    #[test]
    fn a_row_takes_its_conversation_else_a_pid_in_its_tree() {
        let list = parse_list(NEWER.as_bytes()).unwrap();
        let by_id = pick(&list, Some(&list[2].session_id.to_ascii_uppercase()), &[]).unwrap();
        assert_eq!(by_id.status, "idle");
        assert_eq!(pick(&list, None, &[7, 41002]).unwrap().status, "waiting");
        assert_eq!(pick(&list, Some("00000000-0000-4000-8000-000000000000"), &[41001]).unwrap().status, "busy");
        assert!(pick(&list, None, &[9]).is_none());
    }

    fn user(text: &str) -> Value {
        json!({"type":"user","message":{"role":"user","content":text}})
    }
    fn assistant(stop: Option<&str>, text: &str) -> Value {
        json!({"type":"assistant","message":{"model":"claude-opus-5-5","stop_reason":stop,"content":[{"type":"text","text":text}]}})
    }
    fn api_error(kind: &str, text: &str) -> Value {
        json!({"type":"assistant","isApiErrorMessage":true,"error":kind,"message":{"model":"<synthetic>","stop_reason":"stop_sequence","content":[{"type":"text","text":text}]}})
    }

    #[test]
    fn claude_turns_from_the_last_conversation_line() {
        assert_eq!(claude_tail(&lines(&[user("fix it")])).turn, Some("open"));
        assert_eq!(claude_tail(&lines(&[user("fix it"), assistant(Some("tool_use"), "")])).turn, Some("open"));
        assert_eq!(claude_tail(&lines(&[user("fix it"), assistant(None, "partial")])).turn, Some("open"));
        let done = claude_tail(&lines(&[user("fix it"), assistant(Some("end_turn"), "Done.")]));
        assert_eq!(done.turn, Some("done"));
        assert_eq!(done.model.as_deref(), Some("claude-opus-5-5"));
        let tool_result = json!({"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"x","content":"ok"}]}});
        assert_eq!(claude_tail(&lines(&[assistant(Some("tool_use"), ""), tool_result])).turn, Some("open"));
        let interrupted = json!({"type":"user","message":{"content":[{"type":"text","text":"[Request interrupted by user]"}]}});
        assert_eq!(claude_tail(&lines(&[user("go"), interrupted])).turn, Some("stopped"));
        // meta lines, harness blocks, subagent lines and other line types never decide
        let meta = json!({"type":"user","isMeta":true,"message":{"content":"<local-command-caveat>x</local-command-caveat>"}});
        let side = json!({"type":"assistant","isSidechain":true,"message":{"stop_reason":"tool_use","content":[]}});
        let snap = json!({"type":"file-history-snapshot","snapshot":{}});
        let t = claude_tail(&lines(&[assistant(Some("end_turn"), "ok"), meta, user("<command-name>/exit</command-name>"), user("<local-command-stdout>bye</local-command-stdout>"), side, snap]));
        assert_eq!(t.turn, Some("done"));
        assert_eq!(claude_tail(&[]).turn, None);
    }

    #[test]
    fn an_open_ask_user_question_is_a_question() {
        let ask = json!({"type":"assistant","message":{"stop_reason":"tool_use","content":[{"type":"tool_use","id":"t1","name":"AskUserQuestion","input":{}}]}});
        let t = claude_tail(&lines(&[user("plan it"), ask.clone()]));
        assert_eq!((t.turn, t.question), (Some("open"), true));
        let answered = json!({"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t1","content":"A"}]}});
        assert!(!claude_tail(&lines(&[user("plan it"), ask, answered])).question);
    }

    #[test]
    fn claude_limit_and_login_lines_keep_their_text_until_the_person_types() {
        let limit = "You've hit your weekly limit · resets Nov 30 at 5pm (Asia/Seoul)";
        let t = claude_tail(&lines(&[user("go"), api_error("rate_limit", limit)]));
        assert_eq!(t.turn, Some("stopped"));
        assert_eq!(t.error, Some(TailError { kind: "limit", text: limit.into() }));
        // a synthetic line names no model
        assert_eq!(t.model, None);
        let auth = claude_tail(&lines(&[api_error("authentication_failed", "Login expired · Please run /login")]));
        assert_eq!(auth.error.unwrap().kind, "auth");
        let busy = claude_tail(&lines(&[api_error("server_error", "API Error: Repeated 529 Overloaded errors.")]));
        assert_eq!(busy.error.unwrap().kind, "transient");
        // the reset time at the end of a long line survives the cut
        let long = format!("{} · resets Dec 1 at 6am (Asia/Seoul)", "x".repeat(60));
        let kept = claude_tail(&lines(&[api_error("rate_limit", &long)])).error.unwrap().text;
        assert!(kept.ends_with("resets Dec 1 at 6am (Asia/Seoul)"), "{kept}");
        assert!(kept.chars().count() <= REASON_MAX);
        // /login and its output do not clear it; a typed message does, and opens a turn
        let after = claude_tail(&lines(&[api_error("authentication_failed", "Login expired"), user("<command-name>/login</command-name>")]));
        assert_eq!(after.error.unwrap().kind, "auth");
        let typed = claude_tail(&lines(&[api_error("rate_limit", limit), user("try again")]));
        assert_eq!((typed.turn, typed.error), (Some("open"), None));
        // a turn another agent put in the person's place opens a turn but leaves the error
        let injected = claude_tail(&lines(&[api_error("rate_limit", limit), user("<task-notification>done</task-notification>")]));
        assert_eq!(injected.turn, Some("open"));
        assert_eq!(injected.error.unwrap().kind, "limit");
    }

    #[test]
    fn a_retry_note_after_the_turn_opened_is_a_retry() {
        let retry = json!({"type":"system","subtype":"api_error","level":"error","retryInMs":5000});
        assert!(claude_tail(&lines(&[user("go"), retry.clone()])).retrying);
        // one before the turn ended is over
        assert!(!claude_tail(&lines(&[user("go"), retry, assistant(Some("end_turn"), "ok")])).retrying);
    }

    fn ev(kind: &str) -> Value {
        json!({"type":"event_msg","payload":{"type":kind}})
    }

    #[test]
    fn codex_turns_from_its_events() {
        assert_eq!(codex_tail(&[ev("task_started")]).turn, Some("open"));
        assert_eq!(codex_tail(&[ev("task_started"), ev("token_count"), ev("task_complete")]).turn, Some("done"));
        assert_eq!(codex_tail(&[ev("task_started"), ev("turn_aborted")]).turn, Some("stopped"));
        let meta = json!({"type":"session_meta","payload":{"id":"x"}});
        assert_eq!(codex_tail(&[ev("task_complete"), meta]).turn, Some("stopped"));
        // no boundary in the window, but Codex is doing things
        let item = json!({"type":"response_item","payload":{"type":"reasoning"}});
        assert_eq!(codex_tail(&[item]).turn, Some("open"));
        assert_eq!(codex_tail(&[ev("token_count")]).turn, None);
        let ctx = json!({"type":"turn_context","payload":{"model":"gpt-5.5-codex"}});
        assert_eq!(codex_tail(&[ctx, ev("task_started")]).model.as_deref(), Some("gpt-5.5-codex"));
    }

    #[test]
    fn a_pending_request_user_input_is_a_question_until_answered() {
        let call = json!({"type":"response_item","payload":{"type":"function_call","name":"request_user_input","call_id":"c1","arguments":"{}"}});
        let out = json!({"type":"response_item","payload":{"type":"function_call_output","call_id":"c1","output":"A"}});
        assert!(codex_tail(&[ev("task_started"), call.clone()]).question);
        assert!(!codex_tail(&[ev("task_started"), call.clone(), out]).question);
        assert!(!codex_tail(&[ev("task_started"), call.clone(), ev("turn_aborted")]).question);
        let typed = json!({"type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"never mind"}]}});
        assert!(!codex_tail(&[ev("task_started"), call, typed]).question);
        // the async one does not hold the turn for the person
        let not_blocking = json!({"type":"response_item","payload":{"type":"function_call","name":"request_user_input_async","call_id":"c2","arguments":"{}"}});
        assert!(!codex_tail(&[ev("task_started"), not_blocking]).question);
    }

    #[test]
    fn codex_errors_and_stream_retries() {
        let err = json!({"type":"event_msg","payload":{"type":"error","message":"You've hit your usage limit. Try again at 9:00 PM."}});
        let t = codex_tail(&[ev("task_started"), err.clone(), ev("task_complete")]);
        assert_eq!(t.error.unwrap().kind, "limit");
        let typed = json!({"type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"again"}]}});
        assert_eq!(codex_tail(&[err, typed]).error, None);
        let stream = json!({"type":"event_msg","payload":{"type":"stream_error","message":"Reconnecting... 1/5"}});
        assert!(codex_tail(&[ev("task_started"), stream.clone()]).retrying);
        assert!(!codex_tail(&[ev("task_started"), stream, ev("task_complete")]).retrying);
    }

    fn scratch(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("omher-agent-state-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn a_snapshot_after_the_turn_widens_the_window() {
        // Claude Code 2.1.3xx appends a large snapshot after a turn: the 32 KB tail holds no conversation line
        let d = scratch("snapshot");
        let f = d.join("t.jsonl");
        let snap = json!({"type":"file-history-snapshot","snapshot":{"blob":"y".repeat(60 * 1024)}});
        let body = [user("fix it"), assistant(Some("end_turn"), "Done."), snap].iter().map(|v| v.to_string()).collect::<Vec<_>>().join("\n") + "\n";
        std::fs::write(&f, body).unwrap();
        let size = std::fs::metadata(&f).unwrap().len();
        assert!(size > TAIL_WINDOWS[0]);
        let mut file = File::open(&f).unwrap();
        assert_eq!(claude_tail(&tail_lines(&mut file, size, TAIL_WINDOWS[0])).turn, None, "the first window alone holds no conversation line");
        let t = read_tail(&f, "claude", false).unwrap();
        assert_eq!(t.turn, Some("done"));
        assert!(t.changed_at > 0.0);
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn finds_the_conversation_file_by_name_inside_the_home_only() {
        let root = scratch("find");
        let id = "11111111-2222-4333-8444-555555555555";
        std::fs::create_dir_all(root.join("projects/-w-api")).unwrap();
        std::fs::write(root.join(format!("projects/-w-api/{id}.jsonl")), "{}\n").unwrap();
        assert!(find_file(&root, "claude", id).unwrap().ends_with(format!("{id}.jsonl")));
        assert_eq!(find_file(&root, "claude", "../etc/passwd"), None);
        let day = root.join("sessions/2026/11/28");
        std::fs::create_dir_all(&day).unwrap();
        std::fs::write(day.join(format!("rollout-2026-11-28T10-00-00-{id}.jsonl")), "{}\n").unwrap();
        assert!(find_file(&root, "codex", id).is_some());
        assert_eq!(find_file(&root, "codex", "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70"), None);
        #[cfg(unix)]
        {
            // a link to a file outside the home is refused
            let other = scratch("find-out");
            let id2 = "0e2c5a8e-6c1b-4f7e-9a3d-2b1c4d5e6f70";
            std::fs::write(other.join("x.jsonl"), "{}\n").unwrap();
            std::os::unix::fs::symlink(other.join("x.jsonl"), root.join(format!("projects/-w-api/{id2}.jsonl"))).unwrap();
            assert_eq!(find_file(&root, "claude", id2), None);
            let _ = std::fs::remove_dir_all(&other);
        }
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn rows_without_a_live_terminal_or_of_another_cli_read_nothing() {
        let asks = vec![
            Ask { pty: 1, agent: "claude".into(), conversation: None, list: false, edits: true, hooks: true },
            Ask { pty: 2, agent: "grok".into(), conversation: None, list: true, edits: true, hooks: true },
        ];
        let got = facts(&asks, &|_| None);
        assert_eq!(got.len(), 1);
        assert_eq!((got[0].pty, got[0].status, got[0].tail.is_none()), (1, None, true));
    }

    #[test]
    fn the_hook_record_is_read_only_when_asked_for_a_live_claude_row_with_its_conversation() {
        let home = std::env::temp_dir().join(format!("omher-agent-state-hooks-{}", std::process::id()));
        let id = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";
        let read = std::sync::Mutex::new(Vec::<String>::new());
        let hook = |s: &str| {
            read.lock().unwrap().push(s.to_string());
            Some(crate::claude_hooks::Hook { event: "stop".into(), at: 1.0, tool: None })
        };
        let seen = |_: &Ask| Some(RowSeen { home: home.clone(), account_env: Vec::new(), tree: Vec::new() });
        let ask = |agent: &str, conversation: Option<&str>, hooks: bool| Ask { pty: 1, agent: agent.into(), conversation: conversation.map(str::to_string), list: false, edits: false, hooks };
        // asked, a Claude Code row with its conversation: read, by that id only
        let got = facts_with(&[ask("claude", Some(id), true)], &seen, &hook);
        assert_eq!(got[0].hook.as_ref().map(|h| h.event.as_str()), Some("stop"));
        assert_eq!(*read.lock().unwrap(), [id]);
        // the switch off, Codex, no conversation or one that is not a UUID, an ended row: nothing is read
        for a in [ask("claude", Some(id), false), ask("codex", Some(id), true), ask("claude", None, true), ask("claude", Some("../x"), true)] {
            assert!(facts_with(std::slice::from_ref(&a), &seen, &hook)[0].hook.is_none(), "{a:?}");
        }
        assert!(facts_with(&[ask("claude", Some(id), true)], &|_| None, &hook)[0].hook.is_none());
        assert_eq!(read.lock().unwrap().len(), 1);
        // with the switch off the answer is what it was before rule 66: no hook and no list time on the wire
        let off = serde_json::to_value(&facts_with(&[ask("claude", Some(id), false)], &seen, &hook)[0]).unwrap();
        assert!(off.get("hook").is_none() && off.get("listAt").is_none(), "{off}");
        let on = serde_json::to_value(&got[0]).unwrap();
        assert_eq!(on["hook"], json!({"event": "stop", "at": 1.0}));
    }

    /// A `claude` that never exits, and one that exits at once but leaves a process holding its output open (a shim's
    /// node, a helper): the list comes back absent within the timeout and nothing it started is left running. The
    /// fake `claude` is `sh -c <script>` (the fixed `agents --json` lands as `$0` and `$1`). Windows is covered by the
    /// same code path with the Job Object of `ProcessTree` (sessions.rs), not by this test.
    #[cfg(unix)]
    #[test]
    fn a_hung_list_never_holds_the_poll_and_leaves_nothing_running() {
        let pid_file = |name: &str| std::env::temp_dir().join(format!("omher-agent-list-{name}-{}", std::process::id()));
        let alive = |pid: i32| unsafe { libc::kill(pid, 0) == 0 };
        for (name, script) in [
            ("hang", "echo $$ > \"$OMHER_PID_FILE\"; exec sleep 30"),
            ("orphan", "sleep 30 & echo $! > \"$OMHER_PID_FILE\"; echo '[]'; exit 0"),
        ] {
            let file = pid_file(name);
            let _ = std::fs::remove_file(&file);
            let argv: Vec<std::ffi::OsString> = vec!["/bin/sh".into(), "-c".into(), script.into()];
            let path = std::env::var_os("PATH").unwrap_or_default();
            let env = vec![("OMHER_PID_FILE".to_string(), file.to_string_lossy().into_owned())];
            let t = Instant::now();
            assert_eq!(run_list(&argv, &path, &env), None, "{name}");
            assert!(t.elapsed() < LIST_TIMEOUT + Duration::from_secs(1), "{name} took {:?}", t.elapsed());
            let pid: i32 = std::fs::read_to_string(&file).unwrap().trim().parse().unwrap();
            // reaped by its parent or killed with its group: gone within a moment
            let gone = (0..50).any(|_| {
                std::thread::sleep(Duration::from_millis(20));
                !alive(pid)
            });
            assert!(gone, "{name}: pid {pid} still runs");
            let _ = std::fs::remove_file(&file);
        }
    }

    /// A link put where the conversation file was found (a same-user process swapping it after the look by path) is
    /// never followed: the open itself refuses it, so nothing outside the home is read (confirm review S7).
    #[cfg(unix)]
    #[test]
    fn a_link_in_the_files_place_is_not_followed() {
        let d = scratch("tail-link");
        let real = d.join("real.jsonl");
        std::fs::write(&real, format!("{}\n", assistant(Some("end_turn"), "Done."))).unwrap();
        assert_eq!(read_tail(&real, "claude", false).unwrap().turn, Some("done"));
        let link = d.join("x.jsonl");
        std::os::unix::fs::symlink(&real, &link).unwrap();
        assert_eq!(read_tail(&link, "claude", true), None);
        let _ = std::fs::remove_dir_all(&d);
    }

    /// A list run that panics leaves its home free: the next ask runs it again instead of waiting on a run that will
    /// never end (confirm review S8).
    #[test]
    fn a_panic_in_a_list_run_leaves_its_home_free_for_the_next() {
        let home = scratch("list-panic");
        let r = std::panic::catch_unwind(|| list_with(&home, || panic!("the list run broke")));
        assert!(r.is_err());
        assert!(!memo().lock().unwrap_or_else(std::sync::PoisonError::into_inner).running.contains(&home));
        let mut ran = false;
        assert_eq!(list_with(&home, || {
            ran = true;
            Some(Vec::new())
        }).map(|l| l.len()), Some(0));
        assert!(ran, "the next ask ran the list again");
        let _ = std::fs::remove_dir_all(&home);
    }

    /// When the last answer was read, on the wall clock (rule 66 weighs a hook reading against it).
    #[test]
    fn the_last_answer_is_dated_on_the_wall_clock() {
        let home = scratch("listed-at");
        let id = "0f0f0f0f-1111-4222-8333-444444444444";
        let before = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_secs_f64() * 1000.0;
        list_with(&home, || Some(vec![Listed { session_id: id.into(), pid: Some(7), status: "idle", waiting_for: None }]));
        let at = listed_at(&home).unwrap();
        assert!(at >= before - 5.0 && at <= before + 5_000.0, "{at} {before}");
        assert_eq!(listed_at(&home.join("never-asked")), None);
        let _ = std::fs::remove_dir_all(&home);
    }

    /// A FIFO put where the conversation file was found (a same-user process swapping it after the look) is never
    /// waited on: the open does not block and the open handle must be a regular file.
    #[cfg(unix)]
    #[test]
    fn a_fifo_in_the_files_place_never_blocks_the_poll() {
        let dir = std::env::temp_dir().join(format!("omher-tail-fifo-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let fifo = dir.join("x.jsonl");
        let c = std::ffi::CString::new(fifo.to_string_lossy().as_bytes()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(c.as_ptr(), 0o600) }, 0);
        let (tx, rx) = std::sync::mpsc::channel();
        let p = fifo.clone();
        std::thread::spawn(move || {
            let _ = tx.send(read_tail(&p, "claude", true));
        });
        assert_eq!(rx.recv_timeout(Duration::from_secs(2)).expect("read_tail blocked on a FIFO"), None);
        let _ = std::fs::remove_dir_all(&dir);
    }

    // ---- rule 64: the files edited, from the same tail lines ----------------------------------------------------

    const T0: &str = "2026-11-29T10:00:00.000Z";
    const T1: &str = "2026-11-29T10:01:00.000Z";
    const T0_MS: f64 = 1_795_946_400_000.0;

    fn call(id: &str, name: &str, input: Value) -> Value {
        json!({"type":"assistant","timestamp":T0,"message":{"stop_reason":"tool_use","content":[{"type":"tool_use","id":id,"name":name,"input":input}]}})
    }
    fn result(id: &str, error: bool, text: &str) -> Value {
        json!({"type":"user","timestamp":T1,"message":{"content":[{"type":"tool_result","tool_use_id":id,"is_error":error,"content":text}]}})
    }
    fn paths(e: &[Edited]) -> Vec<&str> {
        let mut v: Vec<&str> = e.iter().map(|x| x.path.as_str()).collect();
        v.sort_unstable();
        v
    }

    #[test]
    fn claude_edits_are_the_four_edit_tools_with_a_good_result() {
        let lines = vec![
            user("fix the app at /home/u/proj/src/prose.ts"),
            call("e1", "Edit", json!({"file_path":"/home/u/proj/src/app.ts","old_string":"a","new_string":"b"})),
            result("e1", false, "The file /home/u/proj/src/app.ts has been updated."),
            call("e2", "Write", json!({"file_path":"/home/u/proj/src/new.ts","content":"x"})),
            result("e2", false, "File created successfully at: /home/u/proj/src/new.ts"),
            call("e3", "MultiEdit", json!({"file_path":"/home/u/proj/src/multi.ts","edits":[]})),
            result("e3", false, "Applied 2 edits"),
            call("e4", "NotebookEdit", json!({"notebook_path":"/home/u/proj/nb.ipynb","new_source":"x"})),
            result("e4", false, "Updated cell"),
            // reads, searches and shell commands are not edits, whatever path they name
            call("r1", "Read", json!({"file_path":"/home/u/proj/src/read.ts"})),
            result("r1", false, "1 const a = 1"),
            call("r2", "Grep", json!({"pattern":"x","path":"/home/u/proj/src/grep.ts"})),
            result("r2", false, "/home/u/proj/src/found-in-result.ts:1:x"),
            call("r3", "Bash", json!({"command":"sed -i s/a/b/ /home/u/proj/src/sed.ts","file_path":"/home/u/proj/src/bash.ts"})),
            result("r3", false, ""),
            // an edit refused or failed changed nothing; one with no result yet (an approval open) has not happened
            call("x1", "Edit", json!({"file_path":"/home/u/proj/src/refused.ts"})),
            result("x1", true, "The user doesn't want to proceed with this tool use."),
            call("x2", "Write", json!({"file_path":"/home/u/proj/src/pending.ts"})),
            assistant(Some("end_turn"), "I edited /home/u/proj/src/said.ts"),
        ];
        let got = claude_edits(&lines);
        assert_eq!(paths(&got), ["/home/u/proj/nb.ipynb", "/home/u/proj/src/app.ts", "/home/u/proj/src/multi.ts", "/home/u/proj/src/new.ts"]);
        // at the result line's time
        assert!(got.iter().all(|e| e.at == T0_MS + 60_000.0), "{got:?}");
        // a result with no time is not taken (fail closed)
        let untimed = json!({"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"e9","content":"ok"}]}});
        assert!(claude_edits(&[call("e9", "Edit", json!({"file_path":"/home/u/proj/a.ts"})), untimed]).is_empty());
        // a result whose call is not in the lines is nothing
        assert!(claude_edits(&[result("gone", false, "ok")]).is_empty());
    }

    fn item(payload: Value) -> Value {
        json!({"type":"response_item","timestamp":T1,"payload":payload})
    }
    const PATCH: &str = "*** Begin Patch\n*** Update File: src/app.ts\n@@\n-a\n+*** Add File: src/fake-in-content.ts\n*** Add File: src/new.ts\n+x\n*** Delete File: src/old.ts\n*** Update File: src/from.ts\n*** Move to: src/to.ts\n*** End Patch\n";

    #[test]
    fn codex_edits_are_the_files_an_applied_patch_names() {
        let ok_json = "{\"output\":\"Success. Updated the following files:\\nM src/app.ts\\n\",\"metadata\":{\"exit_code\":0,\"duration_seconds\":0.0}}";
        let lines = vec![
            item(json!({"type":"custom_tool_call","status":"completed","call_id":"c1","name":"apply_patch","input":PATCH})),
            item(json!({"type":"custom_tool_call_output","call_id":"c1","output":ok_json})),
        ];
        let got = codex_edits(&lines);
        // a `+` line of the patch's content that looks like a file line is content, not a file line
        assert_eq!(paths(&got), ["src/app.ts", "src/from.ts", "src/new.ts", "src/old.ts", "src/to.ts"]);
        assert!(got.iter().all(|e| e.at == T0_MS + 60_000.0));

        // the shell tool given exactly `apply_patch <patch>`, its output plain text
        let shell = json!({"command":["apply_patch","*** Begin Patch\n*** Update File: /home/u/proj/b.ts\n@@\n-a\n+b\n*** End Patch"],"workdir":"/home/u/proj"}).to_string();
        let via_shell = vec![
            item(json!({"type":"function_call","call_id":"c2","name":"shell","arguments":shell})),
            item(json!({"type":"function_call_output","call_id":"c2","output":"Success. Updated the following files:\nM /home/u/proj/b.ts\n"})),
        ];
        assert_eq!(paths(&codex_edits(&via_shell)), ["/home/u/proj/b.ts"]);
        // the patch tool as a function call
        let args = json!({"input":"*** Begin Patch\n*** Add File: c.ts\n+x\n*** End Patch"}).to_string();
        let fc = vec![
            item(json!({"type":"function_call","call_id":"c3","name":"apply_patch","arguments":args})),
            item(json!({"type":"function_call_output","call_id":"c3","output":{"content":"done","success":true}})),
        ];
        assert_eq!(paths(&codex_edits(&fc)), ["c.ts"]);

        // a script that runs apply_patch, a read and a search are shell commands: not taken
        let heredoc = json!({"command":["bash","-lc","apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: d.ts\n*** End Patch\nEOF"]}).to_string();
        let cat = json!({"command":["cat","e.ts"]}).to_string();
        let rg = json!({"command":["rg","-n","x","f.ts"]}).to_string();
        let mut others = Vec::new();
        for (i, a) in [heredoc, cat, rg].into_iter().enumerate() {
            let id = format!("s{i}");
            others.push(item(json!({"type":"function_call","call_id":id,"name":"shell","arguments":a})));
            others.push(item(json!({"type":"function_call_output","call_id":id,"output":"Success. Updated the following files:\nM d.ts\n"})));
        }
        // a patch that failed, and one with no output yet
        others.push(item(json!({"type":"custom_tool_call","call_id":"f1","name":"apply_patch","input":"*** Begin Patch\n*** Update File: g.ts\n*** End Patch"})));
        others.push(item(json!({"type":"custom_tool_call_output","call_id":"f1","output":"{\"output\":\"apply_patch verification failed: no such line\",\"metadata\":{\"exit_code\":1}}"})));
        others.push(item(json!({"type":"custom_tool_call_output","call_id":"f2","output":"Success. Updated the following files:\nM h.ts\n"})));
        others.push(item(json!({"type":"custom_tool_call","call_id":"f3","name":"apply_patch","input":"*** Begin Patch\n*** Update File: i.ts\n*** End Patch"})));
        // a file line in words: the person's, the agent's, a reasoning summary
        others.push(item(json!({"type":"message","role":"user","content":[{"type":"input_text","text":"*** Begin Patch\n*** Update File: j.ts"}]})));
        others.push(item(json!({"type":"message","role":"assistant","content":[{"type":"output_text","text":"*** Update File: k.ts"}]})));
        assert!(codex_edits(&others).is_empty(), "{:?}", codex_edits(&others));
        // an output that is not a patch tool's own words is no proof it applied
        assert!(!codex_output_ok(&json!("Done")));
        assert!(!codex_output_ok(&json!(null)));
    }

    #[test]
    fn an_edit_path_is_one_short_line_and_the_list_is_capped_to_the_latest() {
        assert_eq!(edit_path(" /home/u/a.ts "), Some("/home/u/a.ts".into()));
        assert_eq!(edit_path("/home/u/a\nb.ts"), None);
        assert_eq!(edit_path("/home/u/a\u{1b}[31m.ts"), None);
        assert_eq!(edit_path(""), None);
        // a line or paragraph separator, and a bidi control that turns the name around ("gpj.exe" read as "exe.jpg")
        for c in ['\u{2028}', '\u{2029}', '\u{202A}', '\u{202E}', '\u{2066}', '\u{2069}'] {
            assert_eq!(edit_path(&format!("/home/u/a{c}b.ts")), None, "{:?}", c);
        }
        assert!(edit_path("/home/u/파일 名前.ts").is_some());
        assert_eq!(edit_path(&format!("/{}", "a".repeat(EDIT_PATH_MAX))), None);
        assert!(edit_path(&format!("/{}", "a".repeat(EDIT_PATH_MAX - 1))).is_some());
        // 40 files, one of them edited twice: one entry per path at its latest time, the newest 32
        let many: Vec<Edited> = (0..40).map(|i| Edited { path: format!("/p/{i}.ts"), at: f64::from(i) }).chain([Edited { path: "/p/0.ts".into(), at: 100.0 }]).collect();
        let got = latest(many);
        assert_eq!(got.len(), EDITS_MAX);
        assert_eq!((got[0].path.as_str(), got[0].at), ("/p/0.ts", 100.0));
        assert_eq!(got.iter().filter(|e| e.path == "/p/0.ts").count(), 1);
        assert_eq!(got[EDITS_MAX - 1].path, "/p/9.ts");
    }

    #[test]
    fn edits_come_from_the_window_read_only_when_asked_and_never_from_a_cut_first_line() {
        let d = scratch("edits");
        let f = d.join("t.jsonl");
        // the first line is a whole edit call, led by spaces (still one JSON value): a window that starts inside them
        // cuts it, and what is left would parse, but a cut line is never read
        let first = format!("{}{}", " ".repeat(40 * 1024), call("e1", "Edit", json!({"file_path":"/home/u/proj/cut.ts"})));
        let body = [first, result("e1", false, "ok").to_string(), call("e2", "Edit", json!({"file_path":"/home/u/proj/kept.ts"})).to_string(), result("e2", false, "ok").to_string(), assistant(Some("end_turn"), "Done.").to_string()].join("\n") + "\n";
        std::fs::write(&f, body).unwrap();
        let t = read_tail(&f, "claude", true).unwrap();
        // the 32 KB window decided (`done`): it alone was read, and its cut first line gave nothing
        assert_eq!(t.turn, Some("done"));
        assert_eq!(paths(&t.edits), ["/home/u/proj/kept.ts"]);
        // not asked: none taken
        assert!(read_tail(&f, "claude", false).unwrap().edits.is_empty());
        // and none leaves the shell then: the field is not even in the answer
        let sent = serde_json::to_value(read_tail(&f, "claude", false).unwrap()).unwrap();
        assert!(sent.get("edits").is_none(), "{sent}");
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn osc7501_event_fills_fallback_status_and_preserves_cli_priority() {
        let mut f = Facts { pty: 7, ..Facts::default() };
        let blocked = crate::osc7501::parse_sequence(b"\x1b]7501;state=blocked:kind=permission:app=myagent:label=Approve deploy\x1b\\").unwrap();
        apply_osc7501(&mut f, Some(blocked.clone()));
        assert_eq!(f.status, Some("waiting"));
        assert_eq!(f.waiting_for.as_deref(), Some("permission"));
        assert_eq!(f.osc_state, Some(blocked));

        // Higher-priority CLI status is preserved when already present.
        let mut f2 = Facts { pty: 8, status: Some("busy"), ..Facts::default() };
        let done = crate::osc7501::parse_sequence(b"\x1b]7501;state=done:app=myagent\x07").unwrap();
        apply_osc7501(&mut f2, Some(done.clone()));
        assert_eq!(f2.status, Some("busy"));
        assert_eq!(f2.osc_state, Some(done));

        // Clear removes osc_state.
        let clear = crate::osc7501::parse_sequence(b"\x1b]7501;state=clear\x1b\\").unwrap();
        apply_osc7501(&mut f2, Some(clear));
        assert_eq!(f2.osc_state, None);
    }
}
