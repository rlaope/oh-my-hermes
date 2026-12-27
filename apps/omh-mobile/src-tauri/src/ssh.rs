//! The SSH client (russh): read the computer's host key, connect with the app's key against the pinned host key,
//! run a command and collect its output, and open the bot chat.

use std::sync::{Arc, Mutex};
use std::time::Duration;

use russh::client::{self, Handle};
use russh::keys::{PrivateKey, PrivateKeyWithHashAlg, PublicKey, PublicKeyOrCertificate};
use russh::ChannelMsg;
use tokio::sync::mpsc;

use crate::config::fingerprint;
use crate::error::LinkError;

const CONNECT_TIMEOUT: Duration = Duration::from_secs(12);
const EXEC_TIMEOUT: Duration = Duration::from_secs(25);

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Target {
    pub host: String,
    pub port: u16,
    pub user: String,
}

impl Target {
    fn addr(&self) -> String {
        format!("{}:{}", self.host, self.port)
    }
}

/// `$SHELL -lc '<command>'`: the computer's login shell, so its login PATH (where `omh` usually is) applies.
pub fn login_shell(command: &str) -> String {
    format!("$SHELL -lc '{}'", command.replace('\'', r"'\''"))
}

enum Expect {
    /// Record the host key and stop before authentication.
    Capture,
    /// Go on only for this key.
    Pinned(PublicKey),
}

pub struct Client {
    expect: Expect,
    seen: Arc<Mutex<Option<PublicKey>>>,
}

fn presented_key(k: &PublicKeyOrCertificate) -> PublicKey {
    match k {
        PublicKeyOrCertificate::PublicKey { key, .. } => PublicKey::new(key.key_data().clone(), ""),
        PublicKeyOrCertificate::Certificate(c) => PublicKey::new(c.public_key().clone(), ""),
    }
}

impl client::Handler for Client {
    type Error = russh::Error;

    async fn check_server_key(&mut self, server_public_key: &PublicKeyOrCertificate) -> Result<bool, Self::Error> {
        let key = presented_key(server_public_key);
        let ok = match &self.expect {
            Expect::Capture => false,
            Expect::Pinned(p) => p.key_data() == key.key_data(),
        };
        if let Ok(mut seen) = self.seen.lock() {
            *seen = Some(key);
        }
        Ok(ok)
    }
}

fn config() -> Arc<client::Config> {
    Arc::new(client::Config {
        inactivity_timeout: None,
        keepalive_interval: Some(Duration::from_secs(15)),
        keepalive_max: 3,
        nodelay: true,
        ..Default::default()
    })
}

fn unreachable(target: &Target, e: impl std::fmt::Display) -> LinkError {
    LinkError::Unreachable { target: target.addr(), detail: e.to_string() }
}

/// The computer's host key, without authenticating: the connection stops right after the key exchange.
pub async fn probe(target: &Target) -> Result<PublicKey, LinkError> {
    let seen = Arc::new(Mutex::new(None));
    let handler = Client { expect: Expect::Capture, seen: seen.clone() };
    let res = tokio::time::timeout(CONNECT_TIMEOUT, client::connect(config(), target.addr(), handler)).await;
    let captured = seen.lock().ok().and_then(|mut s| s.take());
    match (captured, res) {
        (Some(key), _) => Ok(key),
        (None, Err(_)) => Err(LinkError::Timeout { what: "reaching the computer" }),
        (None, Ok(Err(e))) => Err(unreachable(target, e)),
        (None, Ok(Ok(_))) => Err(unreachable(target, "the computer showed no host key")),
    }
}

pub type Connection = Handle<Client>;

/// Connect, refusing any host key but `pinned`, and authenticate with the app's key.
pub async fn connect(target: &Target, pinned: &PublicKey, key: Arc<PrivateKey>) -> Result<Connection, LinkError> {
    let seen = Arc::new(Mutex::new(None));
    let handler = Client { expect: Expect::Pinned(pinned.clone()), seen: seen.clone() };
    let res = tokio::time::timeout(CONNECT_TIMEOUT, client::connect(config(), target.addr(), handler)).await;
    let mut handle = match res {
        Err(_) => return Err(LinkError::Timeout { what: "reaching the computer" }),
        Ok(Ok(h)) => h,
        Ok(Err(e)) => {
            let shown = seen.lock().ok().and_then(|s| s.clone());
            return Err(match shown {
                Some(k) if k.key_data() != pinned.key_data() => LinkError::HostKeyMismatch { pinned: fingerprint(pinned), seen: fingerprint(&k) },
                _ => unreachable(target, e),
            });
        }
    };
    let auth = tokio::time::timeout(CONNECT_TIMEOUT, handle.authenticate_publickey(target.user.clone(), PrivateKeyWithHashAlg::new(key, None)))
        .await
        .map_err(|_| LinkError::Timeout { what: "signing in" })??;
    if !auth.success() {
        return Err(LinkError::AuthRejected);
    }
    Ok(handle)
}

#[derive(Debug, Default)]
pub struct ExecOutput {
    pub exit: Option<u32>,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
}

/// Run `command` on its own channel and collect everything it prints.
pub async fn exec(conn: &Connection, command: &str) -> Result<ExecOutput, LinkError> {
    exec_within(conn, command, EXEC_TIMEOUT).await
}

/// `exec` with its own time limit. A command still running at the limit has its channel closed, so the connection
/// is not left holding it open.
pub async fn exec_within(conn: &Connection, command: &str, limit: Duration) -> Result<ExecOutput, LinkError> {
    let late = || LinkError::Timeout { what: "waiting for the computer's answer" };
    let deadline = tokio::time::Instant::now() + limit;
    let mut ch = tokio::time::timeout_at(deadline, conn.channel_open_session()).await.map_err(|_| late())??;
    let mut out = ExecOutput::default();
    let run = async {
        ch.exec(true, command).await?;
        while let Some(msg) = ch.wait().await {
            match msg {
                ChannelMsg::Data { data } => out.stdout.extend_from_slice(&data),
                ChannelMsg::ExtendedData { data, .. } => out.stderr.extend_from_slice(&data),
                ChannelMsg::ExitStatus { exit_status } => out.exit = Some(exit_status),
                ChannelMsg::Close => break,
                _ => {}
            }
        }
        Ok::<_, LinkError>(())
    };
    let res = tokio::time::timeout_at(deadline, run).await;
    match res {
        Ok(done) => done.map(|()| out),
        Err(_) => {
            let _ = ch.close().await;
            Err(late())
        }
    }
}

/// The chat protocol this app speaks (`PHONE_PROTOCOL` in apps/omher/bridge/omher_bridge.py).
pub const CHAT_PROTOCOL: u64 = 1;
/// One frame from the computer; a file a bot sent is the largest.
const MAX_FRAME: usize = 64 * 1024 * 1024;
/// What a login shell may print before omher answers.
const MAX_PREAMBLE: usize = 1024 * 1024;

/// Cuts a byte stream into lines, without the line break.
#[derive(Default)]
struct Lines {
    held: Vec<u8>,
}

impl Lines {
    fn push(&mut self, data: &[u8], mut line: impl FnMut(&[u8])) {
        let mut rest = data;
        while let Some(at) = rest.iter().position(|b| *b == b'\n') {
            self.held.extend_from_slice(&rest[..at]);
            line(&self.held);
            self.held.clear();
            rest = &rest[at + 1..];
        }
        self.held.extend_from_slice(rest);
    }
}

fn text(line: &[u8]) -> String {
    String::from_utf8_lossy(line).into_owned()
}

/// omher's first line, or None for anything a login shell printed before it.
fn answer(line: &[u8]) -> Option<Result<(), LinkError>> {
    let v: serde_json::Value = serde_json::from_slice(line).ok()?;
    let protocol = v.get("omher_chat")?.as_u64()?;
    let error = v.get("error").and_then(|e| e.as_str());
    Some(match protocol {
        CHAT_PROTOCOL => Ok(()),
        0 => Err(match error {
            Some("omher_closed") => LinkError::OmherClosed,
            Some("not_paired") => LinkError::NotPaired,
            other => failed("0", other.unwrap_or("no reason given")),
        }),
        n if n > CHAT_PROTOCOL => Err(LinkError::AppOld),
        _ => Err(LinkError::OmherOld),
    })
}

fn failed(code: impl std::fmt::Display, stderr: &str) -> LinkError {
    LinkError::CommandFailed { command: crate::CHAT_COMMAND.into(), code: code.to_string(), stderr: stderr.into() }
}

/// The command ended without omher's answer. An omh from before the chat refuses the command with exit code 2.
fn no_answer(exit: Option<u32>, stderr: &[u8]) -> LinkError {
    match exit {
        Some(127) => LinkError::OmhMissing,
        Some(2) => LinkError::OmhOld,
        Some(code) => failed(code, &crate::tail(stderr, 400)),
        None => failed("no exit status", &crate::tail(stderr, 400)),
    }
}

pub enum ChatEvent {
    Frame(String),
    Closed,
}

enum ChatCmd {
    Frame(String),
    Close,
}

/// The open chat: one JSON frame per line each way. Dropping it closes the channel; a bot's turn on the computer
/// goes on.
pub struct Chat {
    tx: mpsc::UnboundedSender<ChatCmd>,
}

impl Chat {
    /// False when the channel is gone.
    pub fn send(&self, frame: String) -> bool {
        self.tx.send(ChatCmd::Frame(frame)).is_ok()
    }
}

impl Drop for Chat {
    fn drop(&mut self) {
        let _ = self.tx.send(ChatCmd::Close);
    }
}

/// Run `command` without a terminal and wait for omher's answer. After it every line goes to `sink`, and one
/// `ChatEvent::Closed` when the channel ends.
pub async fn open_chat<F>(conn: &Connection, command: &str, mut sink: F) -> Result<Chat, LinkError>
where
    F: FnMut(ChatEvent) + Send + 'static,
{
    let late = |_| LinkError::Timeout { what: "waiting for omher's answer" };
    let deadline = tokio::time::Instant::now() + EXEC_TIMEOUT;
    let mut ch = tokio::time::timeout_at(deadline, conn.channel_open_session()).await.map_err(late)??;
    let mut lines = Lines::default();
    let mut early = Vec::new(); // frames that came in the same packet as the answer
    let asked = tokio::time::timeout_at(deadline, async {
        ch.exec(true, command).await?;
        let (mut exit, mut stderr, mut read) = (None, Vec::new(), 0);
        loop {
            match ch.wait().await {
                Some(ChannelMsg::Data { data }) => {
                    let mut said = None;
                    lines.push(&data, |line| match said {
                        None => said = answer(line),
                        Some(_) => early.push(text(line)),
                    });
                    if let Some(said) = said {
                        return said;
                    }
                    read += data.len();
                    if read > MAX_PREAMBLE {
                        return Err(failed("no exit status", "the login shell printed too much"));
                    }
                }
                Some(ChannelMsg::ExtendedData { data, .. }) if stderr.len() < MAX_PREAMBLE => stderr.extend_from_slice(&data),
                Some(ChannelMsg::ExitStatus { exit_status }) => exit = Some(exit_status),
                Some(ChannelMsg::Close) | None => return Err(no_answer(exit, &stderr)),
                Some(_) => {}
            }
        }
    })
    .await
    .map_err(late)
    .and_then(|said| said);
    if let Err(e) = asked {
        let _ = ch.close().await; // or the channel stays open on the kept connection
        return Err(e);
    }
    let (mut read, write) = ch.split();
    let (tx, mut rx) = mpsc::unbounded_channel::<ChatCmd>();
    // Writes and reads run as two tasks, so a write waiting on the SSH window never holds up what the computer sends.
    let (closed_tx, mut closed_rx) = tokio::sync::oneshot::channel::<()>();
    tokio::spawn(async move {
        while let Some(ChatCmd::Frame(frame)) = rx.recv().await {
            let mut line = frame.into_bytes();
            line.push(b'\n');
            if write.data_bytes(line).await.is_err() {
                break;
            }
        }
        let _ = write.close().await;
        let _ = closed_tx.send(());
    });
    tokio::spawn(async move {
        for frame in early {
            sink(ChatEvent::Frame(frame));
        }
        loop {
            tokio::select! {
                msg = read.wait() => match msg {
                    Some(ChannelMsg::Data { data }) => {
                        lines.push(&data, |line| sink(ChatEvent::Frame(text(line))));
                        if lines.held.len() > MAX_FRAME {
                            break;
                        }
                    }
                    Some(ChannelMsg::Close | ChannelMsg::Eof) | None => break,
                    Some(_) => {}
                },
                _ = &mut closed_rx => break,
            }
        }
        sink(ChatEvent::Closed);
    });
    Ok(Chat { tx })
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::Ordering;

    use super::*;
    use crate::AppState;

    #[test]
    fn login_shell_quotes() {
        assert_eq!(login_shell("omh mobile status --json"), "$SHELL -lc 'omh mobile status --json'");
        assert_eq!(login_shell("echo 'a'"), r"$SHELL -lc 'echo '\''a'\'''");
    }

    #[test]
    fn lines_are_cut_wherever_the_packets_end() {
        let mut got = Vec::new();
        let mut lines = Lines::default();
        for part in ["{\"a\":1}\n{\"b\"", ":2", "}\n\n{\"c", "\":\"é"] {
            lines.push(part.as_bytes(), |l| got.push(text(l)));
        }
        assert_eq!(got, ["{\"a\":1}", "{\"b\":2}", ""]);
        assert_eq!(lines.held, "{\"c\":\"é".as_bytes());
    }

    #[test]
    fn omhers_first_line() {
        let kind = |line: &str| answer(line.as_bytes()).map(|r| r.map_err(|e| e.kind()));
        assert_eq!(kind(r#"{"omher_chat":1,"version":"1.4.0"}"#), Some(Ok(())));
        assert_eq!(kind(r#"{"omher_chat":2,"version":"3.0.0"}"#), Some(Err("app_old")));
        assert_eq!(kind(r#"{"omher_chat":0,"error":"omher_closed"}"#), Some(Err("omher_closed")));
        assert_eq!(kind(r#"{"omher_chat":0,"error":"not_paired"}"#), Some(Err("not_paired")));
        assert_eq!(kind(r#"{"omher_chat":0}"#), Some(Err("command_failed")));
        // what a login shell prints is not an answer
        for line in ["", "Welcome", "1", "{}", r#"{"omher_chat":"1"}"#, r#"["omher_chat"]"#] {
            assert_eq!(kind(line), None, "{line:?}");
        }
        assert_eq!(no_answer(Some(127), b"").kind(), "omh_missing");
        assert_eq!(no_answer(Some(2), b"omh mobile: SSH accepts only").kind(), "omh_old");
        assert_eq!(no_answer(Some(1), b"Traceback").kind(), "command_failed");
    }

    #[test]
    fn closing_every_chat_also_ends_one_that_was_still_opening() {
        let state = AppState::new(std::path::PathBuf::new(), std::sync::Arc::new(crate::keybox::Unsealed));
        let chat = || {
            let (tx, rx) = mpsc::unbounded_channel();
            (Chat { tx }, rx)
        };
        let round = state.chat_round.load(Ordering::SeqCst);
        let ((a, mut ra), (b, mut rb), (late, mut rl)) = (chat(), chat(), chat());
        state.install_chat(round, 1, a).unwrap();
        state.install_chat(round, 2, b).unwrap();
        drop(state.chats.lock().unwrap().remove(&1));
        assert!(matches!(ra.try_recv(), Ok(ChatCmd::Close)));
        assert!(rb.try_recv().is_err(), "the other chat is told nothing");
        state.close_chats();
        assert!(matches!(rb.try_recv(), Ok(ChatCmd::Close)));
        assert_eq!(state.install_chat(round, 3, late).unwrap_err().kind(), "no_chat");
        assert!(matches!(rl.try_recv(), Ok(ChatCmd::Close)));
    }
}
