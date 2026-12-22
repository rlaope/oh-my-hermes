//! The SSH client (russh): read the computer's host key, connect with the app's key against the pinned host key,
//! run a command and collect its output, and open the one PTY session.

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

pub enum PtyEvent {
    Data(Vec<u8>),
    Exit(Option<u32>),
}

enum PtyCmd {
    Write(Vec<u8>),
    Resize(u32, u32),
    Close,
}

/// The open PTY channel. Dropping it closes the channel; the program on the computer (the tmux session) keeps
/// running.
pub struct Pty {
    tx: mpsc::UnboundedSender<PtyCmd>,
}

impl Pty {
    pub fn write(&self, bytes: Vec<u8>) -> bool {
        self.tx.send(PtyCmd::Write(bytes)).is_ok()
    }
    pub fn resize(&self, cols: u32, rows: u32) -> bool {
        self.tx.send(PtyCmd::Resize(cols, rows)).is_ok()
    }
    pub fn close(&self) {
        let _ = self.tx.send(PtyCmd::Close);
    }
}

impl Drop for Pty {
    fn drop(&mut self) {
        self.close();
    }
}

/// Open a PTY of `cols`×`rows` running `command`. Output goes to `sink` until the channel closes, then one
/// `PtyEvent::Exit`.
pub async fn open_pty<F>(conn: &Connection, command: &str, cols: u32, rows: u32, mut sink: F) -> Result<Pty, LinkError>
where
    F: FnMut(PtyEvent) + Send + 'static,
{
    let ch = conn.channel_open_session().await?;
    ch.request_pty(true, "xterm-256color", cols.max(1), rows.max(1), 0, 0, &[]).await?;
    ch.exec(true, command).await?;
    let (mut read, write) = ch.split();
    let (tx, mut rx) = mpsc::unbounded_channel::<PtyCmd>();
    // Writes and reads run as two tasks, so a write waiting on the SSH window never holds up the output. The writer
    // tells the reader only when the phone closed the channel, so the reader ends without waiting for the computer's
    // answer. A failed write does not: the channel is going away, and the reader drains it to the exit status.
    let (closed_tx, mut closed_rx) = tokio::sync::oneshot::channel::<()>();
    tokio::spawn(async move {
        while let Some(cmd) = rx.recv().await {
            match cmd {
                PtyCmd::Write(b) => {
                    let _ = write.data_bytes(b).await;
                }
                PtyCmd::Resize(c, r) => {
                    let _ = write.window_change(c.max(1), r.max(1), 0, 0).await;
                }
                PtyCmd::Close => {
                    let _ = write.close().await;
                    let _ = closed_tx.send(());
                    break;
                }
            }
        }
    });
    tokio::spawn(async move {
        let mut exit = None;
        // set once the writer has gone without a Close, so the finished receiver is not polled again
        let mut writer_gone = false;
        loop {
            tokio::select! {
                msg = read.wait() => match msg {
                    Some(ChannelMsg::Data { data }) | Some(ChannelMsg::ExtendedData { data, .. }) => sink(PtyEvent::Data(data.to_vec())),
                    Some(ChannelMsg::ExitStatus { exit_status }) => exit = Some(exit_status),
                    Some(ChannelMsg::Close) | None => break,
                    Some(_) => {}
                },
                closed = &mut closed_rx, if !writer_gone => match closed {
                    Ok(()) => break,
                    Err(_) => writer_gone = true,
                },
            }
        }
        sink(PtyEvent::Exit(exit));
    });
    Ok(Pty { tx })
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::Ordering;

    use super::*;
    use crate::{with_session, AppState};

    #[test]
    fn login_shell_quotes() {
        assert_eq!(login_shell("omh mobile status --json"), "$SHELL -lc 'omh mobile status --json'");
        assert_eq!(login_shell("echo 'a'"), r"$SHELL -lc 'echo '\''a'\'''");
    }

    /// A session slot holding a real `Pty`; the receiver sees what its channel is told.
    fn install(state: &AppState) -> (u32, mpsc::UnboundedReceiver<PtyCmd>) {
        let id = state.next_session.fetch_add(1, Ordering::SeqCst);
        let (tx, rx) = mpsc::unbounded_channel();
        *state.session.lock().unwrap() = Some((id, Pty { tx }));
        (id, rx)
    }

    #[test]
    fn an_older_open_leaves_the_newer_channel_open() {
        let state = AppState::new(std::path::PathBuf::new());
        // the older open has its id but has not closed the previous channel yet when the newer one is installed
        let older = state.next_session.fetch_add(1, Ordering::SeqCst);
        let (newer, mut rx) = install(&state);
        state.close_session_before(older);
        assert!(with_session(&state, newer, |_| ()).is_ok(), "the newer session is still usable");
        assert!(rx.try_recv().is_err(), "the newer channel is sent nothing");

        // the next open closes it, and so does an explicit close
        state.close_session_before(newer + 1);
        assert!(matches!(rx.try_recv(), Ok(PtyCmd::Close)));
        let (_, mut rx) = install(&state);
        state.close_session();
        assert!(matches!(rx.try_recv(), Ok(PtyCmd::Close)));
    }
}
