//! The conversation files Claude Code and Codex keep (BOUNDARY rule 30), read-only: where a CLI keeps them
//! ([`cli_home`]), whether one conversation's file is there ([`conversation_state`]), a rollout path's id
//! ([`rollout_id`]), and the bounded head and tail reads rules 58 and 70 use.
//!
//! Only the CLIs' own conversation files are read, never written: Claude Code transcripts
//! (`<claude config>/projects/<folder slug>/<uuid>.jsonl`) and Codex rollouts
//! (`<codex home>/sessions/YYYY/MM/DD/rollout-*.jsonl`). Every file read must lie inside the CLI's own home once its
//! links are resolved ([`inside`]). No credential, token or config file is opened. Each file is read in bounded
//! pieces (its head and its tail), so a long conversation costs the same as a short one.
use std::fs::File;
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};

use serde_json::Value;

use crate::sessions::is_uuid;

/// Lines read from the start of a file (its folder, its first message), within its first [`HEAD`].
const HEAD_LINES: usize = 200;
/// Of those, the lines a Claude Code transcript's own folder (`cwd`) is looked for in: Claude Code writes it in the
/// first few lines, and the folder's slug cannot be turned back into it (`-` stands for every other character).
const CWD_LINES: usize = 40;
/// Bytes read from the start of a file (its folder, first message).
const HEAD: u64 = 256 * 1024;
/// Bytes read from the end of a file (its latest lines).
const TAIL: u64 = 1024 * 1024;

/// The two agents whose conversation files omher looks at.
pub fn lists(agent: &str) -> bool {
    matches!(agent, "claude" | "codex")
}

/// The folder a CLI keeps its conversations in, as a new session of it would use: the home of the account
/// Settings › Accounts picked for new sessions (`account_env`), else the variable omher itself runs with, else
/// `~/.claude` / `~/.codex`.
pub fn cli_home(home: &Path, agent: &str, account_env: &[(String, String)], env: &dyn Fn(&str) -> Option<String>) -> Option<PathBuf> {
    let (var, dir) = match agent {
        "claude" => ("CLAUDE_CONFIG_DIR", ".claude"),
        "codex" => ("CODEX_HOME", ".codex"),
        _ => return None,
    };
    let picked = account_env.iter().find(|(k, _)| k == var).map(|(_, v)| v.clone());
    Some(picked.or_else(|| env(var).filter(|v| !v.is_empty())).map(PathBuf::from).unwrap_or_else(|| home.join(dir)))
}

/// Claude Code's project folder for a cwd: every character that is not an ASCII letter or digit becomes `-`, once per
/// UTF-16 unit as Claude Code's own replace counts them (a character outside the BMP, an emoji, is two `-`). The cwd is
/// taken as given: a decomposed (NFD) Hangul syllable is three characters there, so its slug is longer than the
/// composed one's.
pub fn claude_slug(cwd: &str) -> String {
    let mut out = String::with_capacity(cwd.len());
    for c in cwd.chars() {
        if c.is_ascii_alphanumeric() {
            out.push(c);
        } else {
            out.extend(std::iter::repeat('-').take(c.len_utf16()));
        }
    }
    out
}

/// `p` when it is a real file (not a link) inside `root` once both are resolved; else `None`.
pub fn inside(root: &Path, p: &Path) -> Option<PathBuf> {
    let meta = std::fs::symlink_metadata(p).ok()?;
    if meta.file_type().is_symlink() || !meta.is_file() {
        return None;
    }
    let real = p.canonicalize().ok()?;
    let base = root.canonicalize().ok()?;
    real.starts_with(&base).then_some(real)
}

/// Whole lines from `[start, start + len)` of `path`: a line cut by either edge is dropped.
fn lines_in(path: &Path, start: u64, len: u64) -> Vec<Value> {
    let Ok(mut f) = File::open(path) else { return Vec::new() };
    let size = f.metadata().map(|m| m.len()).unwrap_or(0);
    let start = start.min(size);
    if f.seek(SeekFrom::Start(start)).is_err() {
        return Vec::new();
    }
    let mut buf = Vec::new();
    if f.take(len).read_to_end(&mut buf).is_err() {
        return Vec::new();
    }
    let mut parts: Vec<&[u8]> = buf.split(|b| *b == b'\n').collect();
    if start > 0 && !parts.is_empty() {
        parts.remove(0); // begins mid-line
    }
    if start + (buf.len() as u64) < size {
        parts.pop(); // ends mid-line
    }
    parts.into_iter().filter(|l| !l.is_empty()).filter_map(|l| serde_json::from_slice(l).ok()).collect()
}

/// The first whole lines of `path`, parsed: at most `max` lines, all within its first [`HEAD`] bytes, read one at a
/// time so that a short file or an early `done` costs only what was read. A line cut by the [`HEAD`] edge is dropped,
/// a line that is not JSON skipped (it still counts).
fn head_lines(path: &Path, max: usize, done: &dyn Fn(&[Value]) -> bool) -> Vec<Value> {
    let Ok(f) = File::open(path) else { return Vec::new() };
    let mut r = BufReader::new(f.take(HEAD));
    let (mut out, mut line, mut used) = (Vec::new(), Vec::new(), 0u64);
    for _ in 0..max {
        line.clear();
        match r.read_until(b'\n', &mut line) {
            Ok(0) | Err(_) => break,
            Ok(n) => used += n as u64,
        }
        if line.last() != Some(&b'\n') && used >= HEAD {
            break; // cut by the edge
        }
        if let Ok(v) = serde_json::from_slice::<Value>(&line) {
            out.push(v);
            if done(&out) {
                break;
            }
        }
    }
    out
}

/// The head of a file: [`head_lines`] read to its line cap.
pub(crate) fn head(path: &Path) -> Vec<Value> {
    head_lines(path, HEAD_LINES, &|_| false)
}

/// The folder a Claude Code transcript ran in, from its own first [`CWD_LINES`] lines.
pub(crate) fn claude_cwd(lines: &[Value]) -> Option<&str> {
    lines.iter().take(CWD_LINES).map(|o| s(o, "cwd")).find(|c| !c.is_empty())
}

/// All of a file when small, else its last [`TAIL`] bytes: where its latest title is.
pub(crate) fn last_part(path: &Path) -> Vec<Value> {
    let size = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
    lines_in(path, size.saturating_sub(TAIL), TAIL)
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

/// How a user turn begins when the person did not type it: the AGENTS.md block Codex sends first, Claude Code's
/// caveat and interrupted-request notes, the summary Claude Code puts in after compacting a long conversation, its
/// retry note after a malformed tool call, and the boilerplate of a Codex collaboration turn (another agent's task or
/// message, or a worker's brief). A turn that starts with `<` (command tags, `<system-reminder>`,
/// `<task-notification>`, `<teammate-message …>`, `<cross-session-message …>`, Codex's environment block) is never
/// typed text either.
const NOT_TYPED: [&str; 9] = [
    "# AGENTS.md instructions",
    "Caveat:",
    "[Request interrupted",
    "This session is being continued from a previous conversation",
    "Your tool call was malformed",
    "Message Type: NEW_TASK",
    "Message Type: MESSAGE",
    "Message Type: FINAL_ANSWER",
    "You are a worker agent",
];

/// Text the person typed, not what the CLI or another agent put in the user turn: such a turn names no
/// conversation and is not the person's side of it.
fn typed(text: &str) -> bool {
    let t = text.trim_start();
    !t.is_empty() && !t.starts_with('<') && !NOT_TYPED.iter().any(|m| t.starts_with(m))
}

/// `2026-11-12T15:28:55.873Z` → seconds since the epoch (UTC; a fraction kept). `None` when it is not that shape.
pub fn iso_secs(t: &str) -> Option<f64> {
    let b = t.as_bytes();
    if b.len() < 20 || b[4] != b'-' || b[7] != b'-' || b[10] != b'T' || b[13] != b':' || b[16] != b':' {
        return None;
    }
    let n = |r: std::ops::Range<usize>| t.get(r).and_then(|x| x.parse::<i64>().ok());
    let (y, mo, d, h, mi, se) = (n(0..4)?, n(5..7)?, n(8..10)?, n(11..13)?, n(14..16)?, n(17..19)?);
    if !(1..=12).contains(&mo) || !(1..=31).contains(&d) {
        return None;
    }
    let rest = &t[19..];
    let frac = rest.strip_prefix('.').map(|r| r.trim_end_matches('Z')).and_then(|f| format!("0.{f}").parse::<f64>().ok()).unwrap_or(0.0);
    // days from civil (Howard Hinnant)
    let y2 = if mo <= 2 { y - 1 } else { y };
    let era = y2.div_euclid(400);
    let yoe = y2 - era * 400;
    let doy = (153 * (if mo > 2 { mo - 3 } else { mo + 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    let days = era * 146_097 + doe - 719_468;
    Some((days * 86_400 + h * 3_600 + mi * 60 + se) as f64 + frac)
}

// ---- Claude Code ------------------------------------------------------------------------------

/// The text of a Claude Code user line the person typed (not a tool result, a subagent's, or a line Claude Code marks
/// as its own: meta, a compaction summary, one shown only in the transcript). In a list of text blocks each block is
/// judged on its own, as for Codex: an editor's context block written before the prompt (`<ide_opened_file>…`,
/// `<ide_selection>…`) is passed over and the prompt after it kept.
pub(crate) fn claude_user_text(o: &Value) -> Option<String> {
    let flag = |k: &str| o.get(k).and_then(Value::as_bool) == Some(true);
    if s(o, "type") != "user" || ["isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly"].iter().any(|k| flag(k)) {
        return None;
    }
    let text = match &o["message"]["content"] {
        Value::String(t) => t.clone(),
        Value::Array(blocks) => blocks.iter().filter(|b| s(b, "type") == "text").map(|b| s(b, "text")).filter(|t| typed(t)).collect::<Vec<_>>().join("\n"),
        _ => return None,
    };
    typed(&text).then_some(text)
}

// ---- Codex ------------------------------------------------------------------------------------

/// The text of a Codex user message the person typed (Codex's own AGENTS.md and environment blocks left out).
pub(crate) fn codex_user_text(o: &Value) -> Option<String> {
    let p = &o["payload"];
    if s(o, "type") != "response_item" || s(p, "type") != "message" || s(p, "role") != "user" {
        return None;
    }
    let text = p["content"].as_array()?.iter().filter(|b| s(b, "type") == "input_text").map(|b| s(b, "text")).filter(|t| typed(t)).collect::<Vec<_>>().join("\n");
    (!text.trim().is_empty()).then_some(text)
}

/// The Codex conversation id a rollout path names: the path must be a real file (no link) inside `root` (the Codex
/// home, [`cli_home`]) once both are resolved, at `sessions/YYYY/MM/DD/rollout-*-<uuid>.jsonl` there. A TERMINALS
/// Codex session asks with the paths its Codex process holds open (`fg::codex_conversation`, rule 11); only the id
/// comes back, and the file is not opened.
pub fn rollout_id(root: &Path, path: &Path) -> Option<String> {
    let real = inside(root, path)?;
    let rel = real.strip_prefix(root.canonicalize().ok()?).ok()?;
    let parts: Vec<&str> = rel.iter().map(|c| c.to_str()).collect::<Option<_>>()?;
    let &[top, y, m, d, name] = parts.as_slice() else { return None };
    let digits = |s: &str, n: usize| s.len() == n && s.bytes().all(|b| b.is_ascii_digit());
    if top != "sessions" || !digits(y, 4) || !digits(m, 2) || !digits(d, 2) {
        return None;
    }
    let stem = name.strip_prefix("rollout-")?.strip_suffix(".jsonl")?;
    let cut = stem.len().checked_sub(36)?;
    let id = stem.get(cut..)?;
    (cut > 0 && stem.as_bytes()[cut - 1] == b'-' && is_uuid(id)).then(|| id.to_string())
}

/// Whether `agent`'s conversation `id` has its file in `root` where the CLI looks for it when asked to continue it:
/// `exists`, `absent`, or `unknown` when a folder could not be read. Only names are looked at, links followed as
/// the CLI follows them, and no file is opened. Claude Code: `<root>/projects/*/<id>.jsonl` (any project folder, so
/// a folder name Claude Code shortened or a cwd reached through a link still counts). Codex: a rollout named
/// `rollout-*-<id>.jsonl` under `<root>/sessions` (`YYYY/MM/DD`) or `<root>/archived_sessions`.
pub fn conversation_state(root: &Path, agent: &str, id: &str) -> Result<&'static str, String> {
    if !is_uuid(id) {
        return Err("not a conversation id".into());
    }
    let (found, unknown) = match agent {
        "claude" => {
            // each project folder is asked for that one name, as Claude Code does
            let name = format!("{id}.jsonl");
            let mut unknown = false;
            let mut found = false;
            match std::fs::read_dir(root.join("projects")) {
                Err(e) => unknown = !not_found(&e),
                Ok(rd) => {
                    for e in rd {
                        let Ok(e) = e else {
                            unknown = true;
                            continue;
                        };
                        match std::fs::metadata(e.path().join(&name)) {
                            Ok(m) if m.is_file() => {
                                found = true;
                                break;
                            }
                            Ok(_) => {}
                            // a file beside the project folders (.DS_Store) has no name under it
                            Err(err) => unknown |= !not_found(&err) && std::fs::metadata(e.path()).map(|m| m.is_dir()).unwrap_or(true),
                        }
                    }
                }
            }
            (found, unknown)
        }
        "codex" => {
            let suffix = format!("-{id}.jsonl");
            let named = |p: &Path| p.file_name().and_then(|x| x.to_str()).is_some_and(|x| x.starts_with("rollout-") && x.ends_with(&suffix));
            let (a, ua) = seek(&root.join("sessions"), 3, &named);
            if a {
                (true, ua)
            } else {
                let (b, ub) = seek(&root.join("archived_sessions"), 3, &named);
                (b, ua || ub)
            }
        }
        _ => return Err(format!("{agent} conversations are not listed")),
    };
    Ok(if found {
        "exists"
    } else if unknown {
        "unknown"
    } else {
        "absent"
    })
}

fn not_found(e: &std::io::Error) -> bool {
    e.kind() == std::io::ErrorKind::NotFound
}

/// A file `want` takes (by name) in `dir` or in folders up to `depth` levels under it, links followed: whether one
/// was found, and whether any folder or entry could not be read (every error but NotFound). Only a link is asked what
/// it points to; any other entry's type comes with the folder's listing.
fn seek(dir: &Path, depth: u32, want: &dyn Fn(&Path) -> bool) -> (bool, bool) {
    let rd = match std::fs::read_dir(dir) {
        Ok(rd) => rd,
        Err(e) => return (false, !not_found(&e)),
    };
    let mut unknown = false;
    for e in rd {
        let Ok(e) = e else {
            unknown = true;
            continue;
        };
        let p = e.path();
        let named = want(&p);
        if !named && depth == 0 {
            continue;
        }
        let Ok(kind) = e.file_type() else {
            unknown = true;
            continue;
        };
        let (file, folder) = if kind.is_symlink() {
            match std::fs::metadata(&p) {
                Ok(m) => (m.is_file(), m.is_dir()),
                Err(err) => {
                    unknown |= !not_found(&err);
                    continue;
                }
            }
        } else {
            (kind.is_file(), kind.is_dir())
        };
        if named && file {
            return (true, unknown);
        }
        if folder && depth > 0 {
            let (f, u) = seek(&p, depth - 1, want);
            if f {
                return (true, unknown || u);
            }
            unknown |= u;
        }
    }
    (false, unknown)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn a_conversation_is_found_by_name_in_any_project_folder_or_rollout_day() {
        let root = tmp("state");
        let n = |agent: &str, id: &str| conversation_state(&root, agent, id).unwrap();
        // no projects or sessions folder yet: nothing was written
        assert_eq!(n("claude", C1), "absent");
        assert_eq!(n("codex", X1), "absent");
        // a folder name Claude Code shortened (200 characters and a hash) is still a project folder
        let long = format!("-{}-1a2b3c", "x".repeat(200));
        std::fs::create_dir_all(root.join("projects").join(&long)).unwrap();
        std::fs::write(root.join("projects").join(&long).join(format!("{C1}.jsonl")), "{}\n").unwrap();
        std::fs::write(root.join("projects").join(".DS_Store"), "").unwrap();
        assert_eq!(n("claude", C1), "exists");
        assert_eq!(n("claude", C2), "absent");
        // a project folder that is a link to the real one: followed, as Claude Code follows it
        #[cfg(unix)]
        {
            let real = tmp("state-real");
            std::fs::write(real.join(format!("{C2}.jsonl")), "{}\n").unwrap();
            std::os::unix::fs::symlink(&real, root.join("projects").join("-linked")).unwrap();
            assert_eq!(n("claude", C2), "exists");
            let _ = std::fs::remove_dir_all(real);
        }
        // Codex: a rollout of that id on any day, or archived
        let day = root.join("sessions").join("2026").join("11").join("22");
        std::fs::create_dir_all(&day).unwrap();
        std::fs::write(day.join(format!("rollout-2026-11-22T10-00-00-{X1}.jsonl")), "{}\n").unwrap();
        assert_eq!(n("codex", X1), "exists");
        assert_eq!(n("codex", X2), "absent");
        std::fs::create_dir_all(root.join("archived_sessions")).unwrap();
        std::fs::write(root.join("archived_sessions").join(format!("rollout-2026-11-01T10-00-00-{X2}.jsonl")), "{}\n").unwrap();
        assert_eq!(n("codex", X2), "exists");
        // a rollout that is a link to the real file counts; a broken link does not
        #[cfg(unix)]
        {
            let x3 = "01a1d060-6967-74c3-8b7c-33c05229878c";
            let real = tmp("state-rollout");
            std::fs::write(real.join("r.jsonl"), "{}\n").unwrap();
            std::os::unix::fs::symlink(real.join("r.jsonl"), day.join(format!("rollout-2026-11-22T11-00-00-{x3}.jsonl"))).unwrap();
            assert_eq!(n("codex", x3), "exists");
            std::fs::remove_file(real.join("r.jsonl")).unwrap();
            assert_eq!(n("codex", x3), "absent");
            let _ = std::fs::remove_dir_all(real);
        }
        // not a UUID, or an agent whose conversations are not looked at
        assert!(conversation_state(&root, "claude", "../x").is_err());
        assert!(conversation_state(&root, "grok", C1).is_err());
        let _ = std::fs::remove_dir_all(root);
    }

    #[cfg(unix)]
    #[test]
    fn a_folder_that_cannot_be_read_makes_it_unknown_not_absent() {
        use std::os::unix::fs::PermissionsExt;
        let root = tmp("state-perm");
        let shut = root.join("projects").join("-shut");
        std::fs::create_dir_all(&shut).unwrap();
        std::fs::set_permissions(&shut, std::fs::Permissions::from_mode(0o000)).unwrap();
        // root can read anything: the check means nothing there
        let readable = std::fs::read_dir(&shut).is_ok();
        if !readable {
            assert_eq!(conversation_state(&root, "claude", C1).unwrap(), "unknown");
        }
        std::fs::set_permissions(&shut, std::fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(conversation_state(&root, "claude", C1).unwrap(), "absent");
        let _ = std::fs::remove_dir_all(root);
    }

    const C1: &str = "11111111-2222-4333-8444-555555555555";
    const C2: &str = "22222222-2222-4333-8444-555555555555";
    const X1: &str = "01a1d060-4ab7-72b2-b02b-1dbee1d5f52c";
    const X2: &str = "01a1d060-6967-74c3-8b7c-33c05229878b";

    fn tmp(name: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("omher-past-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn write(p: &Path, lines: &[Value]) {
        std::fs::create_dir_all(p.parent().unwrap()).unwrap();
        let mut f = File::create(p).unwrap();
        for l in lines {
            writeln!(f, "{l}").unwrap();
        }
    }

    fn codex_file(id: &str, cwd: &str) -> Vec<Value> {
        vec![
            serde_json::json!({"timestamp": "2026-11-12T15:28:55.873Z", "type": "session_meta", "payload": {"id": id, "cwd": cwd, "originator": "codex-tui", "source": "cli"}}),
            serde_json::json!({"timestamp": "2026-11-12T15:28:56.000Z", "type": "response_item", "payload": {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "rules"}]}}),
            serde_json::json!({"timestamp": "2026-11-12T15:28:56.000Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "# AGENTS.md instructions for /w\n..."}, {"type": "input_text", "text": "<environment_context>x</environment_context>"}]}}),
            serde_json::json!({"timestamp": "2026-11-12T15:29:00.000Z", "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Remember COBALT please"}]}}),
            serde_json::json!({"timestamp": "2026-11-12T15:29:05.000Z", "type": "response_item", "payload": {"type": "reasoning", "summary": []}}),
            serde_json::json!({"timestamp": "2026-11-12T15:29:08.000Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "[external_agent_tool_result]\n{}\n[/external_agent_tool_result]"}]}}),
            serde_json::json!({"timestamp": "2026-11-12T15:29:09.000Z", "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Remembered."}]}}),
        ]
    }

    #[test]
    fn a_rollout_path_gives_its_id_only_inside_the_home_and_by_its_name() {
        let root = tmp("rollout-id");
        let day = root.join("sessions/2026/11/20");
        let ok = day.join(format!("rollout-2026-11-20T00-23-46-{X1}.jsonl"));
        write(&ok, &codex_file(X1, "/w"));
        assert_eq!(rollout_id(&root, &ok).as_deref(), Some(X1));
        // not a rollout's name, no UUID in it, not under sessions/YYYY/MM/DD
        for bad in [
            day.join(format!("{X1}.jsonl")),
            day.join(format!("rollout-{X1}.jsonl")),
            day.join(format!("rollout-2026-11-20T00-23-46-{X1}.json")),
            day.join(format!("rollout-2026-11-20T00-23-46x{X1}.jsonl")),
            day.join("rollout-2026-11-20T00-23-46-01a1d060-4ab7-72b2-b02b-1dbee1d5f52g.jsonl"),
            day.join("history.jsonl"),
            root.join(format!("sessions/2026/11/rollout-2026-11-20T00-23-46-{X1}.jsonl")),
            root.join(format!("sessions/26/11/20/rollout-2026-11-20T00-23-46-{X1}.jsonl")),
            root.join(format!("archived_sessions/2026/11/20/rollout-2026-11-20T00-23-46-{X1}.jsonl")),
            root.join(format!("sessions/2026/11/20/x/rollout-2026-11-20T00-23-46-{X1}.jsonl")),
        ] {
            write(&bad, &codex_file(X1, "/w"));
            assert!(rollout_id(&root, &bad).is_none(), "{}", bad.display());
        }
        // a folder, a path that does not exist
        assert!(rollout_id(&root, &day).is_none());
        assert!(rollout_id(&root, &day.join(format!("rollout-2026-11-20T00-23-47-{X2}.jsonl"))).is_none());
        // a rollout outside the home, a link to it in the home, and a linked day folder
        #[cfg(unix)]
        {
            use std::os::unix::fs::symlink;
            let away = tmp("rollout-id-away");
            let far = away.join(format!("sessions/2026/11/20/rollout-2026-11-20T00-23-46-{X2}.jsonl"));
            write(&far, &codex_file(X2, "/w"));
            assert!(rollout_id(&root, &far).is_none());
            assert_eq!(rollout_id(&away, &far).as_deref(), Some(X2));
            let link = day.join(format!("rollout-2026-11-20T00-23-48-{X2}.jsonl"));
            symlink(&far, &link).unwrap();
            assert!(rollout_id(&root, &link).is_none());
            symlink(away.join("sessions/2026/11/20"), root.join("sessions/2026/11/21")).unwrap();
            assert!(rollout_id(&root, &root.join(format!("sessions/2026/11/21/rollout-2026-11-20T00-23-46-{X2}.jsonl"))).is_none());
            let _ = std::fs::remove_dir_all(away);
        }
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn the_home_follows_the_picked_account_then_the_env_then_the_default() {
        let h = Path::new("/home/you");
        let none = |_: &str| None;
        let env = |k: &str| (k == "CLAUDE_CONFIG_DIR").then(|| "/env/claude".to_string());
        assert_eq!(cli_home(h, "claude", &[], &none), Some(h.join(".claude")));
        assert_eq!(cli_home(h, "codex", &[], &none), Some(h.join(".codex")));
        assert_eq!(cli_home(h, "claude", &[], &env), Some(PathBuf::from("/env/claude")));
        let acct = [("CLAUDE_CONFIG_DIR".to_string(), "/home/you/.omher/accounts/claude/work".to_string())];
        assert_eq!(cli_home(h, "claude", &acct, &env), Some(PathBuf::from("/home/you/.omher/accounts/claude/work")));
        assert_eq!(cli_home(h, "omo", &[], &none), None);
        assert!(lists("claude") && lists("codex") && !lists("omo") && !lists("../claude"));
    }

    #[test]
    fn iso_times_and_typed_text() {
        assert_eq!(iso_secs("1970-01-01T00:00:00.000Z"), Some(0.0));
        assert_eq!(iso_secs("2026-11-12T15:28:55.500Z"), Some(1_794_497_335.5));
        assert_eq!(iso_secs("2024-02-29T00:00:00Z"), Some(1_709_164_800.0));
        assert_eq!(iso_secs("nope"), None);
        assert!(typed("hello") && !typed("<command-name>/x</command-name>") && !typed("  ") && !typed("# AGENTS.md instructions for /w"));
    }
}
