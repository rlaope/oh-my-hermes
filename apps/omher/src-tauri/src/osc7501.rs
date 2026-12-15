//! Open `OSC 7501` status protocol parser (Program Status Protocol).
//!
//! Parses streaming terminal output for sequences of the form:
//!
//! ```text
//! ESC ] 7501 ; state=<working|blocked|done|idle|error|clear>[:app=<name>][:label=<text>] (ESC \ | BEL)
//! ```
//!
//! Both ST (`\x1b\\`) and BEL (`\x07`) terminators are supported, and arbitrary chunk boundaries
//! (including 1-byte reads) are handled cleanly without allocating unbounded memory.
//!
//! State mapping:
//! - `working` -> [`Status::Working`]
//! - `blocked` -> [`Status::Waiting`]
//! - `done`    -> [`Status::Done`]
//! - `idle`    -> [`Status::Idle`]
//! - `error`   -> [`Status::Error`]
//! - `clear`   -> [`Status::Idle`] with `clear: true`

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

/// Longest OSC 7501 payload accepted; longer bodies are skipped and ignored.
pub const MAX_BODY: usize = 4096;
/// Longest key name accepted; a longer key drops the whole report.
pub const MAX_KEY: usize = 16;
/// Longest `app` identifier kept.
pub const MAX_APP: usize = 32;
/// Longest sanitized `label` (characters) kept.
pub const MAX_LABEL: usize = 200;
/// Base64 limits from OSC 7501 rev 0.4 (`msg` and `title`).
pub const MAX_MSG_ENC: usize = 2732;
pub const MAX_MSG_DEC: usize = 2048;
pub const MAX_TITLE_ENC: usize = 256;
pub const MAX_TITLE_DEC: usize = 192;

const PREFIX: &[u8] = b"7501;";

/// Normalized terminal/agent badge state mapped from an OSC 7501 report.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Status {
    Working,
    Waiting,
    Done,
    Idle,
    Error,
}

impl Status {
    pub fn as_str(self) -> &'static str {
        match self {
            Status::Working => "working",
            Status::Waiting => "waiting",
            Status::Done => "done",
            Status::Idle => "idle",
            Status::Error => "error",
        }
    }
}

fn is_false(b: &bool) -> bool {
    !*b
}

/// One parsed OSC 7501 status event.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Osc7501Event {
    /// Mapped badge state (`working` -> `Working`, `blocked` -> `Waiting`, `done` -> `Done`, `idle` -> `Idle`).
    pub state: Status,
    /// Original protocol state token (`working`, `blocked`, `done`, `idle`, `error`, `clear`).
    pub raw_state: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub app: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub label: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub kind: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub progress: Option<u8>,
    #[serde(default, skip_serializing_if = "is_false")]
    pub clear: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ScanState {
    Ground,
    Esc,
    Prefix(usize),
    Body,
    BodyEsc,
    Over,
    OverEsc,
}

/// In ground state only ESC ] can start an OSC. Skip whole runs of ANSI redraws even when
/// the read ends mid-escape. Keep a trailing ESC so the next read can complete the pair.
pub(crate) fn next_osc_start(bytes: &[u8]) -> Option<usize> {
    // Bulk byte searches reject most chunks without walking every CSI sequence.
    if bytes.contains(&b']') && bytes.contains(&0x1b) {
        if let Some(i) = bytes.windows(2).position(|pair| pair == b"\x1b]") {
            return Some(i);
        }
    }
    bytes.ends_with(b"\x1b").then(|| bytes.len() - 1)
}

/// Streaming OSC 7501 scanner for PTY output chunks.
#[derive(Debug, Clone)]
pub struct Scanner {
    st: ScanState,
    body: Vec<u8>,
}

impl Default for Scanner {
    fn default() -> Self {
        Self::new()
    }
}

impl Scanner {
    pub fn new() -> Self {
        Self { st: ScanState::Ground, body: Vec::new() }
    }

    /// Feed a chunk of PTY bytes, invoking `on_event` for each valid OSC 7501 event found.
    pub fn feed(&mut self, mut bytes: &[u8], on_event: &mut dyn FnMut(Osc7501Event)) {
        while !bytes.is_empty() {
            if self.st == ScanState::Ground {
                match next_osc_start(bytes) {
                    Some(i) => {
                        bytes = &bytes[i + 1..];
                        // Consume a complete header at once. Split or unrelated headers still use the streaming states.
                        if let Some(body) = bytes.strip_prefix(b"]").and_then(|rest| rest.strip_prefix(PREFIX)) {
                            self.st = ScanState::Body;
                            bytes = body;
                        } else {
                            self.st = ScanState::Esc;
                        }
                    }
                    None => return,
                }
                continue;
            }
            let b = bytes[0];
            bytes = &bytes[1..];
            self.st = match self.st {
                ScanState::Ground => unreachable!(),
                ScanState::Esc if b == b']' => ScanState::Prefix(0),
                ScanState::Esc if b == 0x1b => ScanState::Esc,
                ScanState::Esc => ScanState::Ground,
                ScanState::Prefix(n) if b == PREFIX[n] => {
                    if n + 1 == PREFIX.len() {
                        self.body.clear();
                        ScanState::Body
                    } else {
                        ScanState::Prefix(n + 1)
                    }
                }
                ScanState::Prefix(_) if b == 0x1b => ScanState::Esc,
                ScanState::Prefix(_) => ScanState::Ground,
                ScanState::Body if b == 0x07 => {
                    if let Some(ev) = parse_body(&self.body) {
                        on_event(ev);
                    }
                    ScanState::Ground
                }
                ScanState::Body if b == 0x1b => ScanState::BodyEsc,
                // Unexpected control byte aborts the OSC sequence.
                ScanState::Body if b < 0x20 || b == 0x7f => ScanState::Ground,
                ScanState::Body if self.body.len() >= MAX_BODY => ScanState::Over,
                ScanState::Body => {
                    self.body.push(b);
                    ScanState::Body
                }
                ScanState::BodyEsc if b == b'\\' => {
                    if let Some(ev) = parse_body(&self.body) {
                        on_event(ev);
                    }
                    ScanState::Ground
                }
                ScanState::BodyEsc if b == b']' => ScanState::Prefix(0),
                ScanState::BodyEsc if b == 0x1b => ScanState::Esc,
                ScanState::BodyEsc => ScanState::Ground,
                ScanState::Over if b == 0x07 => ScanState::Ground,
                ScanState::Over if b == 0x1b => ScanState::OverEsc,
                ScanState::Over if b < 0x20 || b == 0x7f => ScanState::Ground,
                ScanState::Over => ScanState::Over,
                ScanState::OverEsc if b == b'\\' => ScanState::Ground,
                ScanState::OverEsc if b == b']' => ScanState::Prefix(0),
                ScanState::OverEsc if b == 0x1b => ScanState::Esc,
                ScanState::OverEsc => ScanState::Over,
            };
            if self.st == ScanState::Ground {
                self.body.clear();
            }
        }
    }

    /// Feed a chunk and return all valid OSC 7501 events parsed from it.
    pub fn feed_vec(&mut self, bytes: &[u8]) -> Vec<Osc7501Event> {
        let mut events = Vec::new();
        self.feed(bytes, &mut |ev| events.push(ev));
        events
    }
}

fn has_control(s: &str) -> bool {
    s.chars().any(|c| {
        let u = c as u32;
        u < 0x20 || (0x7f..=0x9f).contains(&u)
    })
}

fn is_invisible(c: char) -> bool {
    matches!(c as u32, 0x200b..=0x200f | 0x2028..=0x202e | 0x2060..=0x2069 | 0xfeff)
}

fn sanitize_line(text: &str) -> Option<String> {
    let cleaned: String = text.chars().filter(|c| !is_invisible(*c)).collect();
    let one_line = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    let clipped: String = one_line.chars().take(MAX_LABEL).collect();
    (!clipped.is_empty()).then_some(clipped)
}

fn is_valid_app(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= MAX_APP
        && s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
}

fn is_strict_value(s: &str) -> bool {
    s.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b',' | b'+' | b'/' | b'=' | b'-'))
}

const B64STD: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

fn decode_b64_utf8(v: &str, max_bytes: usize) -> Option<String> {
    let b = v.as_bytes();
    let body = b.iter().position(|c| *c == b'=').map_or(b, |i| &b[..i]);
    let pad = b.len() - body.len();
    if pad > 2 || b[body.len()..].iter().any(|c| *c != b'=') || body.len() % 4 == 1 {
        return None;
    }
    if pad > 0 && (body.len() + pad) % 4 != 0 {
        return None;
    }
    let val = |c: u8| B64STD.iter().position(|x| *x == c).map(|v| v as u32);
    let mut out = Vec::with_capacity(body.len() * 3 / 4);
    for chunk in body.chunks(4) {
        let mut n = 0u32;
        for (i, c) in chunk.iter().enumerate() {
            n |= val(*c)? << (18 - 6 * i);
        }
        let keep = chunk.len() * 6 / 8;
        let used = chunk.len() * 6;
        if used % 8 != 0 && (n >> (24 - used)) & ((1 << (used % 8)) - 1) != 0 {
            return None;
        }
        let bytes = [(n >> 16) as u8, (n >> 8) as u8, n as u8];
        out.extend_from_slice(&bytes[..keep]);
        if out.len() > max_bytes {
            return None;
        }
    }
    let text = String::from_utf8(out).ok()?;
    if has_control(&text) {
        return None;
    }
    Some(text)
}

/// Parse the body between `ESC ] 7501 ;` and `ST`/`BEL`.
pub fn parse_body(body: &[u8]) -> Option<Osc7501Event> {
    if body.is_empty() || body.len() > MAX_BODY {
        return None;
    }
    let text = std::str::from_utf8(body).ok()?;
    if text.trim() == "?" || has_control(text) {
        return None;
    }

    let mut pairs: HashMap<&str, &str> = HashMap::new();
    for raw in text.split(':') {
        let Some(eq) = raw.find('=') else { continue };
        let k = raw[..eq].trim();
        let v = raw[eq + 1..].trim();
        if k.is_empty() || !k.bytes().all(|b| b.is_ascii_lowercase()) {
            continue;
        }
        if k.len() > MAX_KEY {
            return None;
        }
        // `label` may carry human-readable UTF-8 text (including spaces); `msg`/`title` are
        // validated strictly as base64 below (dropping the report whole on invalid base64);
        // other protocol keys use strict ASCII tokens.
        if !matches!(k, "label" | "msg" | "title") && !is_strict_value(v) {
            continue;
        }
        pairs.insert(k, v);
    }

    // Sub-record reports (`id=...`) do not alter the root session status.
    if pairs.contains_key("id") {
        return None;
    }

    let raw_state = *pairs.get("state")?;
    if raw_state == "clear" {
        return Some(Osc7501Event {
            state: Status::Idle,
            raw_state: "clear".to_string(),
            app: None,
            label: None,
            kind: None,
            progress: None,
            clear: true,
        });
    }

    let state = match raw_state {
        "working" => Status::Working,
        "blocked" => Status::Waiting,
        "done" => Status::Done,
        "idle" => Status::Idle,
        "error" => Status::Error,
        _ => return None,
    };

    // Validate optional base64 fields from rev 0.4 (`msg`, `title`) and drop whole report if invalid.
    let mut decoded_msg: Option<String> = None;
    let mut decoded_title: Option<String> = None;
    for (key, enc_max, dec_max, slot) in [
        ("msg", MAX_MSG_ENC, MAX_MSG_DEC, &mut decoded_msg),
        ("title", MAX_TITLE_ENC, MAX_TITLE_DEC, &mut decoded_title),
    ] {
        if let Some(&v) = pairs.get(key) {
            if v.len() > enc_max {
                return None;
            }
            let decoded = decode_b64_utf8(v, dec_max)?;
            *slot = sanitize_line(&decoded);
        }
    }

    let app = pairs
        .get("app")
        .copied()
        .filter(|a| is_valid_app(a))
        .map(|a| a.to_ascii_lowercase());

    let label = pairs
        .get("label")
        .copied()
        .and_then(sanitize_line)
        .or(decoded_msg)
        .or(decoded_title);

    let kind = if raw_state == "blocked" {
        pairs
            .get("kind")
            .copied()
            .filter(|k| matches!(*k, "permission" | "question" | "auth"))
            .map(str::to_string)
    } else {
        None
    };

    let progress = if matches!(raw_state, "working" | "blocked") {
        pairs
            .get("progress")
            .copied()
            .filter(|p| (1..=3).contains(&p.len()) && p.bytes().all(|b| b.is_ascii_digit()))
            .and_then(|p| p.parse::<u8>().ok())
            .filter(|&n| n <= 100)
    } else {
        None
    };

    Some(Osc7501Event {
        state,
        raw_state: raw_state.to_string(),
        app,
        label,
        kind,
        progress,
        clear: false,
    })
}

/// Convenience helper: parse a single complete OSC 7501 sequence from raw bytes.
#[allow(dead_code)]
pub fn parse_sequence(seq: &[u8]) -> Option<Osc7501Event> {
    let mut scanner = Scanner::new();
    scanner.feed_vec(seq).into_iter().last()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn maps_all_standard_states_with_st_and_bel() {
        let cases = [
            (b"\x1b]7501;state=working\x1b\\".as_slice(), Status::Working, "working", false),
            (b"\x1b]7501;state=blocked\x1b\\".as_slice(), Status::Waiting, "blocked", false),
            (b"\x1b]7501;state=done\x07".as_slice(), Status::Done, "done", false),
            (b"\x1b]7501;state=idle\x07".as_slice(), Status::Idle, "idle", false),
            (b"\x1b]7501;state=error\x1b\\".as_slice(), Status::Error, "error", false),
            (b"\x1b]7501;state=clear\x1b\\".as_slice(), Status::Idle, "clear", true),
        ];
        for (seq, want_state, want_raw, want_clear) in cases {
            let ev = parse_sequence(seq).expect("expected valid event");
            assert_eq!(ev.state, want_state);
            assert_eq!(ev.raw_state, want_raw);
            assert_eq!(ev.clear, want_clear);
        }
    }

    #[test]
    fn parses_app_label_kind_and_progress() {
        let ev = parse_sequence(b"\x1b]7501;state=working:app=My_Agent-1.0:label=Building release binary:progress=42\x1b\\").unwrap();
        assert_eq!(ev.state, Status::Working);
        assert_eq!(ev.app.as_deref(), Some("my_agent-1.0"));
        assert_eq!(ev.label.as_deref(), Some("Building release binary"));
        assert_eq!(ev.progress, Some(42));
        assert_eq!(ev.kind, None);

        let blocked = parse_sequence(b"\x1b]7501;state=blocked:kind=permission:app=codex:label=Allow rm?\x07").unwrap();
        assert_eq!(blocked.state, Status::Waiting);
        assert_eq!(blocked.kind.as_deref(), Some("permission"));
        assert_eq!(blocked.app.as_deref(), Some("codex"));
        assert_eq!(blocked.label.as_deref(), Some("Allow rm?"));
    }

    #[test]
    fn skips_redraws_and_keeps_split_osc_for_both_scanners() {
        let mut stream = b"\x1b[32m[build]\x1b[0m\x1b[1A\x1b[K".repeat(64);
        assert_eq!(next_osc_start(&stream), None);
        stream.push(0x1b);
        assert_eq!(next_osc_start(&stream), Some(stream.len() - 1));
        // Consecutive escapes, a real status, then a resume report with a different terminator.
        let first = stream.len();
        stream.extend_from_slice(b"\x1b]7501;state=done\x07\x1b[K[ok]\x1b]7577;clear=1\x1b\\");
        assert_eq!(next_osc_start(&stream), Some(first));
        for split in 0..=stream.len() {
            let mut status = Scanner::new();
            let mut resume = crate::program_resume::Scanner::default();
            let mut events = Vec::new();
            let mut reports = Vec::new();
            for chunk in [&stream[..split], &stream[split..]] {
                status.feed(chunk, &mut |ev| events.push(ev.state));
                resume.feed(chunk, &mut |body| reports.push(body.to_vec()));
            }
            assert_eq!(events, [Status::Done], "split at {split}");
            assert_eq!(reports, [b"clear=1".to_vec()], "split at {split}");
        }
    }

    #[test]
    fn handles_chunk_boundaries_including_single_byte_streaming() {
        let stream = b"prefix text\x1b]7501;state=working:app=runner:label=step 1\x1b\\middle\x1b]7501;state=done:app=runner:label=all green\x07tail";
        let mut scanner = Scanner::new();
        let mut got = Vec::new();
        for b in stream {
            scanner.feed(std::slice::from_ref(b), &mut |ev| got.push(ev));
        }
        assert_eq!(got.len(), 2);
        assert_eq!(got[0].state, Status::Working);
        assert_eq!(got[0].label.as_deref(), Some("step 1"));
        assert_eq!(got[1].state, Status::Done);
        assert_eq!(got[1].label.as_deref(), Some("all green"));

        // Also test split directly inside ST (`\x1b` and `\\`) and prefix (`7501` and `;`).
        let mut s2 = Scanner::new();
        assert!(s2.feed_vec(b"\x1b").is_empty());
        assert!(s2.feed_vec(b"]75").is_empty());
        assert!(s2.feed_vec(b"01;state=blocked").is_empty());
        assert!(s2.feed_vec(b":label=wait\x1b").is_empty());
        let final_ev = s2.feed_vec(b"\\done");
        assert_eq!(final_ev.len(), 1);
        assert_eq!(final_ev[0].state, Status::Waiting);
        assert_eq!(final_ev[0].label.as_deref(), Some("wait"));
    }

    #[test]
    fn ignores_malformed_query_subrecord_and_oversized_sequences_and_recovers() {
        // Feature query `?` is ignored.
        assert_eq!(parse_sequence(b"\x1b]7501;?\x1b\\"), None);
        // Sub-record (`id=...`) is ignored.
        assert_eq!(parse_sequence(b"\x1b]7501;state=working:id=sub/1\x1b\\"), None);
        // Unknown state is ignored.
        assert_eq!(parse_sequence(b"\x1b]7501;state=exploding\x1b\\"), None);
        // Missing state is ignored.
        assert_eq!(parse_sequence(b"\x1b]7501;app=demo:label=hello\x1b\\"), None);
        // Key longer than MAX_KEY drops the whole report.
        assert_eq!(parse_sequence(b"\x1b]7501;state=done:abcdefghijklmnopq=1\x1b\\"), None);
        // Control byte mid-sequence aborts it.
        assert_eq!(parse_sequence(b"\x1b]7501;state=do\nne\x1b\\"), None);
        // Malformed pair without `=` is skipped while valid pairs still parse.
        let ev = parse_sequence(b"\x1b]7501;bogus:state=done:app=tool\x07").unwrap();
        assert_eq!(ev.state, Status::Done);
        assert_eq!(ev.app.as_deref(), Some("tool"));

        // Oversized body (> MAX_BODY) is dropped cleanly, and the next valid sequence still parses!
        let mut big = Vec::new();
        big.extend_from_slice(b"\x1b]7501;state=working:label=");
        big.extend(std::iter::repeat(b'a').take(MAX_BODY + 128));
        big.extend_from_slice(b"\x1b\\");
        big.extend_from_slice(b"\x1b]7501;state=done:app=afterbig\x07");

        let mut scanner = Scanner::new();
        let got = scanner.feed_vec(&big);
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].state, Status::Done);
        assert_eq!(got[0].app.as_deref(), Some("afterbig"));
    }

    #[test]
    fn decodes_base64_msg_and_strips_invisible_characters() {
        // "Need approval" in base64 = "TmVlZCBhcHByb3ZhbA=="
        let ev = parse_sequence(b"\x1b]7501;state=blocked:msg=TmVlZCBhcHByb3ZhbA==\x1b\\").unwrap();
        assert_eq!(ev.state, Status::Waiting);
        assert_eq!(ev.label.as_deref(), Some("Need approval"));

        // Invalid base64 drops the whole report.
        assert_eq!(parse_sequence(b"\x1b]7501;state=blocked:msg=!!!not-b64!!!\x1b\\"), None);

        // Bidi override / zero-width characters in `label` are stripped.
        let bidi = format!("\x1b]7501;state=working:label=hi\u{202E}there\u{200B}!\x1b\\");
        let ev = parse_sequence(bidi.as_bytes()).unwrap();
        assert_eq!(ev.label.as_deref(), Some("hithere!"));

        // Other OSC codes do not interfere.
        let mixed = b"\x1b]0;Window Title\x07\x1b]7577;clear=1\x1b\\\x1b]7501;state=idle\x1b\\";
        let ev = parse_sequence(mixed).unwrap();
        assert_eq!(ev.state, Status::Idle);
    }
}
