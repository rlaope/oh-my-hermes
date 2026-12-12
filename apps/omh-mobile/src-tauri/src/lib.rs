//! omh-mobile: links a phone to one computer over SSH, shows that computer's and OMH's state, and opens the one
//! mobile OMH session in a terminal (docs/OMH-MOBILE.md).

pub mod config;
pub mod error;
pub mod files;
pub mod hostkey;
pub mod keys;
pub mod ssh;
pub mod status;
pub mod widget;

use std::path::PathBuf;
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::time::SystemTime;

use russh::keys::{PrivateKey, PublicKey};
use serde::Serialize;
use tauri::ipc::{Channel, InvokeResponseBody};
use tauri::{Manager, State};

use config::{AppConfig, Link, PinnedHostKey};
use error::LinkError;
use hostkey::Probe;
use ssh::{Connection, Pty, PtyEvent, Target};

pub const STATUS_COMMAND: &str = "omh mobile status --json";
pub const SESSION_COMMAND: &str = "omh mobile session";
/// The Hermes Agent TUI in its own tmux session; byte-identical to the key in the computer's allowlist
/// (src/surfaces/mobile_pair.py, _APP_COMMANDS).
pub const HERMES_SESSION_COMMAND: &str = "omh mobile session --hermes";

/// What the terminal opens. The page names one of these; only the fixed command each maps to ever reaches the computer.
#[derive(serde::Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum SessionKind {
    Omh,
    Hermes,
}

impl SessionKind {
    pub fn command(self) -> &'static str {
        match self {
            SessionKind::Omh => SESSION_COMMAND,
            SessionKind::Hermes => HERMES_SESSION_COMMAND,
        }
    }
}

/// The open SSH connection, reused by every status poll and the terminal while it lasts.
struct Live {
    target: Target,
    pinned: String,
    conn: Arc<Connection>,
}

pub struct AppState {
    dir: PathBuf,
    config_lock: tokio::sync::Mutex<()>,
    live: tokio::sync::Mutex<Option<Live>>,
    last_probe: Mutex<Option<(String, u16, PublicKey)>>,
    session: Mutex<Option<(u32, Pty)>>,
    next_session: AtomicU32,
    key: Mutex<Option<Arc<PrivateKey>>>,
}

impl AppState {
    pub fn new(dir: PathBuf) -> Self {
        AppState {
            dir,
            config_lock: tokio::sync::Mutex::new(()),
            live: tokio::sync::Mutex::new(None),
            last_probe: Mutex::new(None),
            session: Mutex::new(None),
            next_session: AtomicU32::new(1),
            key: Mutex::new(None),
        }
    }

    fn key(&self) -> Result<Arc<PrivateKey>, LinkError> {
        let mut slot = self.key.lock().map_err(LinkError::storage)?;
        if let Some(k) = slot.as_ref() {
            return Ok(k.clone());
        }
        files::ensure_dir(&self.dir).map_err(LinkError::storage)?;
        let k = Arc::new(keys::ensure_key(&self.dir)?);
        *slot = Some(k.clone());
        Ok(k)
    }

    fn view(&self, cfg: &AppConfig) -> ConfigView {
        ConfigView {
            link: cfg.link.clone(),
            pinned_fingerprint: cfg.pin().map(|p| p.fingerprint.clone()),
            data_dir: self.dir.display().to_string(),
        }
    }

    async fn forget_connection(&self) {
        self.live.lock().await.take();
    }

    fn close_session(&self) {
        if let Ok(mut s) = self.session.lock() {
            s.take();
        }
    }

    /// The connection for the configured link and its pinned host key: the open one, or a new one.
    async fn connection(&self) -> Result<Arc<Connection>, LinkError> {
        let cfg = config::load(&self.dir)?;
        let link = cfg.link.as_ref().ok_or(LinkError::NotConfigured)?;
        let pin = cfg.pin().ok_or(LinkError::NotPinned)?;
        let target = Target { host: link.host.clone(), port: link.port, user: link.user.clone() };
        let mut live = self.live.lock().await;
        if let Some(l) = live.as_ref() {
            if l.target == target && l.pinned == pin.fingerprint && !l.conn.is_closed() {
                return Ok(l.conn.clone());
            }
        }
        live.take();
        let conn = Arc::new(ssh::connect(&target, &pin.public_key()?, self.key()?).await?);
        *live = Some(Live { target, pinned: pin.fingerprint.clone(), conn: conn.clone() });
        Ok(conn)
    }

    /// Run a command; a connection that died (or hangs) since its last use is opened again once.
    async fn run(&self, command: &str) -> Result<ssh::ExecOutput, LinkError> {
        let conn = self.connection().await?;
        match ssh::exec(&conn, command).await {
            Err(LinkError::Ssh { .. } | LinkError::Timeout { .. }) => {
                self.forget_connection().await;
                let conn = self.connection().await?;
                ssh::exec(&conn, command).await
            }
            other => other,
        }
    }
}

#[derive(Serialize)]
pub struct ConfigView {
    link: Option<Link>,
    pinned_fingerprint: Option<String>,
    data_dir: String,
}

#[derive(Serialize)]
pub struct SnapshotSaved {
    path: String,
    saved_at: String,
}

fn tail(bytes: &[u8], max: usize) -> String {
    let s = String::from_utf8_lossy(bytes);
    let s = s.trim();
    let start = s.char_indices().rev().nth(max.saturating_sub(1)).map(|(i, _)| i).unwrap_or(0);
    s[start..].to_string()
}

/// The status command's result: the payload as printed and its typed reading.
pub fn read_status(out: &ssh::ExecOutput) -> Result<status::Payload, LinkError> {
    match out.exit {
        Some(0) => status::parse_status(&String::from_utf8_lossy(&out.stdout)),
        Some(127) => Err(LinkError::OmhMissing),
        code => Err(LinkError::CommandFailed {
            command: STATUS_COMMAND.to_string(),
            code: code.map(|c| c.to_string()).unwrap_or_else(|| "no exit status".into()),
            stderr: tail(&out.stderr, 400),
        }),
    }
}

#[tauri::command]
async fn config_get(state: State<'_, AppState>) -> Result<ConfigView, LinkError> {
    Ok(state.view(&config::load(&state.dir)?))
}

#[tauri::command]
async fn config_set(state: State<'_, AppState>, link: Link) -> Result<ConfigView, LinkError> {
    let _guard = state.config_lock.lock().await;
    let old = config::load(&state.dir)?;
    let new = old.with_link(link)?;
    files::ensure_dir(&state.dir).map_err(LinkError::storage)?;
    config::save(&state.dir, &new)?;
    let same_target = matches!((&old.link, &new.link), (Some(a), Some(b)) if a.host == b.host && a.port == b.port && a.user == b.user);
    if !same_target {
        state.forget_connection().await;
        state.close_session();
    }
    Ok(state.view(&new))
}

#[tauri::command]
async fn public_key(state: State<'_, AppState>) -> Result<String, LinkError> {
    keys::public_line(state.key()?.as_ref())
}

#[tauri::command]
async fn connect_probe(state: State<'_, AppState>) -> Result<Probe, LinkError> {
    let cfg = config::load(&state.dir)?;
    let link = cfg.link.clone().ok_or(LinkError::NotConfigured)?;
    let target = Target { host: link.host.clone(), port: link.port, user: link.user.clone() };
    let seen = ssh::probe(&target).await?;
    let probe = hostkey::judge(&cfg, &seen);
    *state.last_probe.lock().map_err(LinkError::storage)? = Some((link.host, link.port, seen));
    Ok(probe)
}

/// The key `fingerprint` may pin: only the one the last probe showed, and only for the link's host and port.
fn pinnable(link: &Link, probed: Option<(String, u16, PublicKey)>, fingerprint: &str) -> Result<PublicKey, LinkError> {
    match probed {
        Some((h, p, k)) if h == link.host && p == link.port && config::fingerprint(&k) == fingerprint => Ok(k),
        _ => Err(LinkError::InvalidLink { detail: "That fingerprint is not the one the computer showed. Check the computer again.".into() }),
    }
}

/// Pin the key the last probe showed, if `fingerprint` is the one the person was shown for this link.
#[tauri::command]
async fn pin_host_key(state: State<'_, AppState>, fingerprint: String) -> Result<ConfigView, LinkError> {
    let _guard = state.config_lock.lock().await;
    let cfg = config::load(&state.dir)?;
    let link = cfg.link.clone().ok_or(LinkError::NotConfigured)?;
    let probed = state.last_probe.lock().map_err(LinkError::storage)?.clone();
    let key = pinnable(&link, probed, &fingerprint)?;
    let new = cfg.with_pin(PinnedHostKey::new(&link.host, link.port, &key)?);
    config::save(&state.dir, &new)?;
    state.forget_connection().await;
    Ok(state.view(&new))
}

#[tauri::command]
async fn status(state: State<'_, AppState>) -> Result<serde_json::Value, LinkError> {
    // the page gets the payload as printed (checked against the typed reading), every field kept
    Ok(read_status(&state.run(&ssh::login_shell(STATUS_COMMAND)).await?)?.raw)
}

#[tauri::command]
async fn widget_snapshot_save(state: State<'_, AppState>, status: serde_json::Value) -> Result<SnapshotSaved, LinkError> {
    let payload = status::read_payload(status)?;
    let cfg = config::load(&state.dir)?;
    let snap = widget::save(&state.dir, cfg.link.as_ref(), payload.raw, SystemTime::now())?;
    Ok(SnapshotSaved { path: state.dir.join(widget::SNAPSHOT_FILE).display().to_string(), saved_at: snap.saved_at })
}

/// Open the mobile session: omh's, or the Hermes Agent TUI's (`kind`). There is one channel: opening again, either
/// kind, closes the phone's previous channel first (the tmux session on the computer stays, and a later open of its
/// kind attaches to it).
#[tauri::command]
async fn session_open(state: State<'_, AppState>, kind: SessionKind, cols: u32, rows: u32, on_data: Channel<InvokeResponseBody>, on_exit: Channel<Option<u32>>) -> Result<u32, LinkError> {
    // the id is taken first: when two opens overlap, the one asked for last is the session, whichever finishes first
    let id = state.next_session.fetch_add(1, Ordering::SeqCst);
    state.close_session();
    let sink = move |ev| match ev {
        PtyEvent::Data(b) => {
            let _ = on_data.send(InvokeResponseBody::Raw(b));
        }
        PtyEvent::Exit(code) => {
            let _ = on_exit.send(code);
        }
    };
    let command = ssh::login_shell(kind.command());
    // Like `run`: the kept connection may have died since its last use (Android destroys a background app's sockets,
    // and the page reattaches as soon as it is back), so a channel that cannot open on it gets one fresh connection.
    let conn = state.connection().await?;
    let pty = match ssh::open_pty(&conn, &command, cols, rows, sink.clone()).await {
        Err(LinkError::Ssh { .. } | LinkError::Timeout { .. }) => {
            state.forget_connection().await;
            let conn = state.connection().await?;
            ssh::open_pty(&conn, &command, cols, rows, sink).await?
        }
        other => other?,
    };
    let mut slot = state.session.lock().map_err(LinkError::storage)?;
    if !is_latest(&state.next_session, id) {
        // a later open has started since: this channel is not the session (dropping it closes it)
        drop(pty);
        return Err(LinkError::NoSession { id });
    }
    *slot = Some((id, pty));
    Ok(id)
}

/// Is `id` the last session id handed out.
fn is_latest(next: &AtomicU32, id: u32) -> bool {
    next.load(Ordering::SeqCst) == id.wrapping_add(1)
}

fn with_session<T>(state: &AppState, id: u32, f: impl FnOnce(&Pty) -> T) -> Result<T, LinkError> {
    let s = state.session.lock().map_err(LinkError::storage)?;
    match s.as_ref() {
        Some((sid, pty)) if *sid == id => Ok(f(pty)),
        _ => Err(LinkError::NoSession { id }),
    }
}

#[tauri::command]
async fn session_write(state: State<'_, AppState>, id: u32, data: Vec<u8>) -> Result<(), LinkError> {
    if with_session(&state, id, |p| p.write(data))? {
        Ok(())
    } else {
        Err(LinkError::NoSession { id })
    }
}

#[tauri::command]
async fn session_resize(state: State<'_, AppState>, id: u32, cols: u32, rows: u32) -> Result<(), LinkError> {
    with_session(&state, id, |p| p.resize(cols, rows)).map(|_| ())
}

/// Detach: close the phone's channel. The session keeps running on the computer.
#[tauri::command]
async fn session_close(state: State<'_, AppState>, id: u32) -> Result<(), LinkError> {
    let mut s = state.session.lock().map_err(LinkError::storage)?;
    if matches!(s.as_ref(), Some((sid, _)) if *sid == id) {
        s.take();
    }
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            app.manage(AppState::new(dir));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            config_get,
            config_set,
            public_key,
            connect_probe,
            pin_host_key,
            status,
            widget_snapshot_save,
            session_open,
            session_write,
            session_resize,
            session_close
        ])
        .run(tauri::generate_context!())
        .expect("omh-mobile failed to start");
}

#[cfg(test)]
mod tests {
    use super::*;

    fn out(exit: Option<u32>, stdout: &str, stderr: &str) -> ssh::ExecOutput {
        ssh::ExecOutput { exit, stdout: stdout.into(), stderr: stderr.into() }
    }

    #[test]
    fn status_exit_codes() {
        assert_eq!(read_status(&out(Some(127), "", "zsh: command not found: omh")).unwrap_err().kind(), "omh_missing");
        let e = read_status(&out(Some(2), "", "usage: omh mobile ...")).unwrap_err();
        assert_eq!(e.kind(), "command_failed");
        assert!(e.to_string().contains("usage: omh mobile"), "{e}");
        assert_eq!(read_status(&out(None, "", "")).unwrap_err().kind(), "command_failed");
        assert_eq!(read_status(&out(Some(0), r#"{"schema_version":"omh_mobile_status/v1"}"#, "")).unwrap().status.schema_version, status::SCHEMA);
    }

    #[test]
    fn session_kinds_map_to_fixed_commands() {
        let kind = |s: &str| serde_json::from_value::<SessionKind>(serde_json::Value::String(s.into()));
        assert_eq!(kind("omh").unwrap().command(), "omh mobile session");
        assert_eq!(kind("hermes").unwrap().command(), "omh mobile session --hermes");
        // anything else is refused before a command is built: the page never supplies command text
        for bad in ["", "Hermes", "omh mobile session", "hermes; id", "terminal"] {
            assert!(kind(bad).is_err(), "{bad:?} must not be a session kind");
        }
        assert_eq!(ssh::login_shell(SessionKind::Hermes.command()), "$SHELL -lc 'omh mobile session --hermes'");
    }

    #[test]
    fn only_the_last_open_is_the_session() {
        let next = AtomicU32::new(1);
        let first = next.fetch_add(1, Ordering::SeqCst);
        assert!(is_latest(&next, first));
        let second = next.fetch_add(1, Ordering::SeqCst);
        assert!(!is_latest(&next, first), "an earlier open that finishes late is not installed");
        assert!(is_latest(&next, second));
    }

    #[test]
    fn pin_guard_takes_only_the_probed_key_for_this_host_and_port() {
        let d = files::testdir::TestDir::new("pin-guard");
        let shown = keys::ensure_key(&d.0.join("a")).unwrap().public_key().clone();
        let other = keys::ensure_key(&d.0.join("b")).unwrap().public_key().clone();
        let link = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        let probed = || Some(("studio.local".to_string(), 22u16, shown.clone()));
        let fp = config::fingerprint(&shown);

        assert_eq!(pinnable(&link, probed(), &fp).unwrap().key_data(), shown.key_data());
        // nothing probed yet
        assert_eq!(pinnable(&link, None, &fp).unwrap_err().kind(), "invalid_link");
        // a fingerprint the probe did not show
        assert_eq!(pinnable(&link, probed(), &config::fingerprint(&other)).unwrap_err().kind(), "invalid_link");
        // the probe was for another host, or another port
        assert!(pinnable(&Link { host: "elsewhere".into(), ..link.clone() }, probed(), &fp).is_err());
        assert!(pinnable(&Link { port: 2222, ..link.clone() }, probed(), &fp).is_err());
    }

    #[test]
    fn tail_keeps_the_end() {
        assert_eq!(tail(b"  abcdef \n", 3), "def");
        assert_eq!(tail("가나다라".as_bytes(), 2), "다라");
        assert_eq!(tail(b"ab", 10), "ab");
    }
}
