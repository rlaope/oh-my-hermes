//! omh-mobile: links a phone to one computer over SSH, shows that computer's and OMH's state, and joins the
//! bot chat of the omher that runs there (docs/OMH-MOBILE.md).

pub mod code;
pub mod config;
pub mod error;
pub mod files;
pub mod hostkey;
pub mod keybox;
pub mod keys;
pub mod ssh;
pub mod status;
pub mod widget;

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::time::SystemTime;

use russh::keys::{PrivateKey, PublicKey};
use serde::Serialize;
use tauri::ipc::Channel;
use tauri::{Manager, State};

use config::{AppConfig, Link, PinnedHostKey};
use error::LinkError;
use hostkey::Probe;
use keybox::Keybox;
use ssh::{Chat, ChatEvent, Connection, Target};

pub const STATUS_COMMAND: &str = "omh mobile status --json";
/// Joins the bot chat of the omher that runs on the computer (src/commands/mobile.py). The page never supplies command text.
pub const CHAT_COMMAND: &str = "omh mobile chat";

/// How long the app may be in the background before the app lock closes it (AWAY_MS in KeyboxPlugin.kt).
#[cfg(mobile)]
const AWAY: std::time::Duration = std::time::Duration::from_secs(120);

/// The open SSH connection, reused by every status poll and the chat while it lasts.
struct Live {
    target: Target,
    pinned: String,
    conn: Arc<Connection>,
}

pub struct AppState {
    dir: PathBuf,
    live: tokio::sync::Mutex<Option<Live>>,
    last_probe: tokio::sync::Mutex<Option<(Link, PublicKey)>>,
    chats: Mutex<HashMap<u32, Chat>>,
    next_chat: AtomicU32,
    /// Goes up when every chat is closed: one that was still opening then is not kept.
    chat_round: AtomicU32,
    key: Mutex<Option<Arc<PrivateKey>>>,
    keybox: Arc<dyn Keybox>,
    /// Nothing uses the key until `unlock`. Always false while the app lock is off.
    locked: AtomicBool,
    /// Goes up when the app comes to the front or leaves it, so that an old countdown does not lock it.
    #[cfg(mobile)]
    visit: AtomicU32,
}

impl AppState {
    pub fn new(dir: PathBuf, keybox: Arc<dyn Keybox>) -> Self {
        AppState {
            locked: AtomicBool::new(keys::lock_is_on(&dir)),
            #[cfg(mobile)]
            visit: AtomicU32::new(0),
            dir,
            live: tokio::sync::Mutex::new(None),
            last_probe: tokio::sync::Mutex::new(None),
            chats: Mutex::new(HashMap::new()),
            next_chat: AtomicU32::new(1),
            chat_round: AtomicU32::new(0),
            key: Mutex::new(None),
            keybox,
        }
    }

    fn key(&self) -> Result<Arc<PrivateKey>, LinkError> {
        self.key_in(&mut *self.key.lock().map_err(LinkError::storage)?)
    }

    fn key_in(&self, slot: &mut Option<Arc<PrivateKey>>) -> Result<Arc<PrivateKey>, LinkError> {
        self.check_unlocked()?;
        if let Some(k) = slot.as_ref() {
            return Ok(k.clone());
        }
        files::ensure_dir(&self.dir).map_err(LinkError::storage)?;
        let k = Arc::new(keys::open_key(&self.dir, self.keybox.as_ref())?);
        *slot = Some(k.clone());
        Ok(k)
    }

    /// Another key in place of one that is lost, never of one that opens. The computer and its pinned key stay.
    fn renew_key(&self) -> Result<Arc<PrivateKey>, LinkError> {
        // one hold of the slot: a second call sees the first one's new key and keeps it
        let mut slot = self.key.lock().map_err(LinkError::storage)?;
        match self.key_in(&mut slot) {
            Err(LinkError::KeyLost) => {
                keys::forget_key(&self.dir)?;
                self.key_in(&mut slot)
            }
            other => other,
        }
    }

    /// Ask for the phone's fingerprint or screen lock. The answer takes as long as the person does.
    async fn confirm(&self, title: String) -> Result<(), LinkError> {
        let keybox = self.keybox.clone();
        tokio::task::spawn_blocking(move || keybox.confirm(&title)).await.map_err(LinkError::storage)?
    }

    /// Android opens the key only just after `confirm`, so a page that skips it gets nothing. A phone whose screen lock
    /// was removed has lost the key: it unlocks to say so.
    async fn unlock(&self, title: String) -> Result<(), LinkError> {
        match self.confirm(title).await {
            Ok(()) | Err(LinkError::NoScreenLock) => {}
            Err(e) => return Err(e),
        }
        let mut slot = self.key.lock().map_err(LinkError::storage)?;
        self.locked.store(false, Ordering::SeqCst);
        match self.key_in(&mut slot) {
            Ok(_) => Ok(()),
            Err(e) => {
                self.locked.store(!matches!(e, LinkError::KeyLost), Ordering::SeqCst);
                Err(e)
            }
        }
    }

    /// Close every connection and drop the opened key, when the app lock is on.
    async fn lock(&self) -> Result<(), LinkError> {
        {
            let mut slot = self.key.lock().map_err(LinkError::storage)?;
            if !keys::lock_is_on(&self.dir) {
                return Ok(());
            }
            self.locked.store(true, Ordering::SeqCst);
            *slot = None;
        }
        self.close_chats();
        self.forget_connection().await;
        Ok(())
    }

    /// Turn the app lock on or off; both take the phone's fingerprint or screen lock. Sealing again the way it already
    /// is would replace the Keystore key before the new file is there, so that changes nothing.
    async fn set_lock(&self, on: bool, title: String) -> Result<(), LinkError> {
        self.key()?;
        self.confirm(title).await?;
        let mut slot = self.key.lock().map_err(LinkError::storage)?;
        let key = self.key_in(&mut slot)?;
        if keys::lock_is_on(&self.dir) == on {
            return Ok(());
        }
        keys::reseal(&self.dir, self.keybox.as_ref(), &key, on)
    }

    fn view(&self, cfg: &AppConfig) -> ConfigView {
        ConfigView {
            link: cfg.link.clone(),
            pinned_fingerprint: cfg.pin().map(|p| p.fingerprint.clone()),
            data_dir: self.dir.display().to_string(),
            locked: self.locked.load(Ordering::SeqCst),
        }
    }

    fn check_unlocked(&self) -> Result<(), LinkError> {
        if self.locked.load(Ordering::SeqCst) { Err(LinkError::Locked) } else { Ok(()) }
    }

    async fn forget_connection(&self) {
        self.live.lock().await.take();
    }

    fn close_chats(&self) {
        self.chat_round.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut chats) = self.chats.lock() {
            chats.clear();
        }
    }

    /// Keep a chat that has opened, unless every chat was closed while it was opening; dropping it closes its channel.
    fn install_chat(&self, round: u32, id: u32, chat: Chat) -> Result<u32, LinkError> {
        let mut chats = self.chats.lock().map_err(LinkError::storage)?;
        if self.chat_round.load(Ordering::SeqCst) != round {
            return Err(LinkError::NoChat { id });
        }
        chats.insert(id, chat);
        Ok(id)
    }

    /// The connection for the configured link and its pinned host key: the open one, or a new one.
    async fn connection(&self) -> Result<Arc<Connection>, LinkError> {
        let mut live = self.live.lock().await; // before the config, so that a forgotten computer is not connected again
        self.check_unlocked()?; // `lock` closes the chats first: a new one must not get the connection it is about to drop
        let cfg = config::load(&self.dir)?;
        let link = cfg.link.as_ref().ok_or(LinkError::NotConfigured)?;
        let pin = cfg.pin().ok_or(LinkError::NotPinned)?;
        let target = Target { host: link.host.clone(), port: link.port, user: link.user.clone() };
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
    locked: bool,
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

/// The app's first page starts with this, also when Android loads it after a long time away (KeyboxPlugin.kt).
#[tauri::command]
async fn app_start(state: State<'_, AppState>) -> Result<ConfigView, LinkError> {
    if keys::lock_is_on(&state.dir) {
        if state.keybox.away_too_long().unwrap_or(true) {
            state.lock().await?;
        }
        let _ = state.keybox.settled(true);
    }
    Ok(state.view(&config::load(&state.dir)?))
}

#[tauri::command]
async fn public_key(state: State<'_, AppState>) -> Result<String, LinkError> {
    keys::public_line(state.key()?.as_ref())
}

#[tauri::command]
async fn unlock(state: State<'_, AppState>, title: String) -> Result<(), LinkError> {
    state.unlock(title).await
}

#[tauri::command]
async fn app_lock_get(state: State<'_, AppState>) -> Result<bool, LinkError> {
    Ok(keys::lock_is_on(&state.dir))
}

#[tauri::command]
async fn app_lock_set(state: State<'_, AppState>, on: bool, title: String) -> Result<bool, LinkError> {
    state.set_lock(on, title).await?;
    Ok(keys::lock_is_on(&state.dir))
}

#[tauri::command]
async fn renew_key(state: State<'_, AppState>) -> Result<String, LinkError> {
    keys::public_line(state.renew_key()?.as_ref())
}

impl AppState {
    /// Serialize setup attempts, including a check that outlives its screen. The active link and its
    /// connection stay untouched until confirmation, even if this target already has a pin.
    /// `code` holds the fingerprints of a connection code (code.rs). A code adds a computer and never changes one: it is
    /// refused while another is linked, for a key it does not name, and for a key that differs from a pin.
    async fn check_link<F>(&self, link: Link, code: Option<&[String]>, probe: impl FnOnce(Target) -> F) -> Result<Probe, LinkError>
    where
        F: std::future::Future<Output = Result<PublicKey, LinkError>>,
    {
        let mut pending = self.last_probe.lock().await;
        self.check_unlocked()?;
        *pending = None;
        let saved = config::load(&self.dir)?;
        let cfg = saved.with_link(link)?;
        let link = cfg.link.clone().ok_or(LinkError::NotConfigured)?;
        if code.is_some() && saved.link.is_some_and(|l| (&l.host, l.port, &l.user) != (&link.host, link.port, &link.user)) {
            return Err(LinkError::OtherComputer);
        }
        let seen = probe(Target { host: link.host.clone(), port: link.port, user: link.user.clone() }).await?;
        let result = hostkey::judge(&cfg, &seen);
        if code.is_some_and(|named| !named.contains(&result.fingerprint) || result.state == hostkey::HostKeyState::Mismatch) {
            return Err(LinkError::CodeMismatch);
        }
        *pending = Some((link, seen));
        Ok(result)
    }

    /// Save the complete checked link and its key in the same atomic write.
    async fn confirm_link(&self, link: Link, fingerprint: &str) -> Result<ConfigView, LinkError> {
        let mut pending = self.last_probe.lock().await;
        self.check_unlocked()?;
        let cfg = config::load(&self.dir)?.with_link(link)?;
        let link = cfg.link.as_ref().ok_or(LinkError::NotConfigured)?;
        let key = match pending.as_ref() {
            Some((checked, key)) if checked == link && config::fingerprint(key) == fingerprint => key,
            _ => return Err(LinkError::InvalidLink { detail: "The computer or fingerprint changed. Check the computer again.".into() }),
        };
        let new = cfg.with_pin(PinnedHostKey::new(&link.host, link.port, key)?);
        files::ensure_dir(&self.dir).map_err(LinkError::storage)?;
        config::save(&self.dir, &new)?;
        *pending = None;
        self.close_chats();
        self.forget_connection().await;
        Ok(self.view(&new))
    }

    /// The key goes first: a crash after it leaves an address that opens nothing, never a key without an owner.
    async fn forget_computer(&self) -> Result<ConfigView, LinkError> {
        let mut pending = self.last_probe.lock().await;
        self.check_unlocked()?;
        *pending = None;
        self.close_chats();
        {
            // one hold of the slot: nobody reads the old key back between the two
            let mut slot = self.key.lock().map_err(LinkError::storage)?;
            keys::forget_key(&self.dir)?;
            *slot = None;
        }
        config::save(&self.dir, &AppConfig::default())?;
        files::remove(&self.dir.join(widget::SNAPSHOT_FILE)).map_err(LinkError::storage)?;
        self.forget_connection().await;
        Ok(self.view(&AppConfig::default()))
    }

    /// Not beside `forget_computer`: a status that was on its way then would come back as the forgotten computer's.
    async fn save_snapshot(&self, status: serde_json::Value) -> Result<SnapshotSaved, LinkError> {
        let _linked = self.last_probe.lock().await;
        let payload = status::read_payload(status)?;
        let link = config::load(&self.dir)?.link.ok_or(LinkError::NotConfigured)?;
        let snap = widget::save(&self.dir, Some(&link), payload.raw, SystemTime::now())?;
        Ok(SnapshotSaved { path: self.dir.join(widget::SNAPSHOT_FILE).display().to_string(), saved_at: snap.saved_at })
    }
}

#[tauri::command]
fn read_code(text: String) -> Result<code::Code, LinkError> {
    code::read(&text)
}

#[tauri::command]
async fn connect_probe(state: State<'_, AppState>, link: Link, code: Option<Vec<String>>) -> Result<Probe, LinkError> {
    state.check_link(link, code.as_deref(), |target| async move { ssh::probe(&target).await }).await
}

#[tauri::command]
async fn pin_host_key(state: State<'_, AppState>, link: Link, fingerprint: String) -> Result<ConfigView, LinkError> {
    state.confirm_link(link, &fingerprint).await
}

#[tauri::command]
async fn status(state: State<'_, AppState>) -> Result<serde_json::Value, LinkError> {
    // the page gets the payload as printed (checked against the typed reading), every field kept
    Ok(read_status(&state.run(&ssh::login_shell(STATUS_COMMAND)).await?)?.raw)
}

#[tauri::command]
async fn widget_snapshot_save(state: State<'_, AppState>, status: serde_json::Value) -> Result<SnapshotSaved, LinkError> {
    state.save_snapshot(status).await
}

/// Open a bot chat: `on_frame` gets every line omher sends, `on_close` one call when the channel ends. A page may hold
/// a few at once, each on its own channel of the one SSH connection.
#[tauri::command]
async fn chat_open(state: State<'_, AppState>, on_frame: Channel<String>, on_close: Channel<()>) -> Result<u32, LinkError> {
    let id = state.next_chat.fetch_add(1, Ordering::SeqCst);
    let round = state.chat_round.load(Ordering::SeqCst);
    let sink = move |ev| match ev {
        ChatEvent::Frame(line) => {
            let _ = on_frame.send(line);
        }
        ChatEvent::Closed => {
            let _ = on_close.send(());
        }
    };
    let command = ssh::login_shell(CHAT_COMMAND);
    // Like `run`: the kept connection may have died since its last use (Android destroys a background app's sockets,
    // and the page connects again as soon as it is back), so a chat that cannot open on it gets one fresh connection.
    let conn = state.connection().await?;
    let chat = match ssh::open_chat(&conn, &command, sink.clone()).await {
        Err(LinkError::Ssh { .. } | LinkError::Timeout { .. }) => {
            state.forget_connection().await;
            let conn = state.connection().await?;
            ssh::open_chat(&conn, &command, sink).await?
        }
        other => other?,
    };
    state.install_chat(round, id, chat)
}

/// Send one frame. A line break would make two frames of it.
#[tauri::command]
async fn chat_send(state: State<'_, AppState>, id: u32, frame: String) -> Result<(), LinkError> {
    match state.chats.lock().map_err(LinkError::storage)?.get(&id) {
        Some(chat) if !frame.contains('\n') && chat.send(frame) => Ok(()),
        _ => Err(LinkError::NoChat { id }),
    }
}

/// Close one chat, or every one: a page that just loaded ends what the page before it left open.
#[tauri::command]
async fn chat_close(state: State<'_, AppState>, id: Option<u32>) -> Result<(), LinkError> {
    match id {
        Some(id) => drop(state.chats.lock().map_err(LinkError::storage)?.remove(&id)),
        None => state.close_chats(),
    }
    Ok(())
}

/// "Forget this computer": its address, its host key, the widgets' data and the app's key. The computer keeps the
/// phone's line until `omh mobile unpair` removes it, but nothing has its key any more.
#[tauri::command]
async fn forget_computer(state: State<'_, AppState>) -> Result<ConfigView, LinkError> {
    state.forget_computer().await
}

/// The app shows its own pages only. A link to anywhere else is opened in the browser by the page (`omhAndroid.openLink`),
/// never in the window that can reach the app's commands.
fn own_page(url: &tauri::Url) -> bool {
    match (url.scheme(), url.host_str()) {
        ("tauri", Some("localhost")) => true,
        ("http" | "https", Some("tauri.localhost")) => url.port().is_none(),
        // `tauri android dev` serves the page from the computer that builds it
        ("http", _) => tauri::is_dev(),
        _ => url.as_str() == "about:blank",
    }
}

fn own_pages_only<R: tauri::Runtime>() -> tauri::plugin::TauriPlugin<R> {
    tauri::plugin::Builder::new("own-pages").on_navigation(|_, url| own_page(url)).build()
}

/// Android may stop the app's clock in the background; then the check at the return locks it (`app_start`).
#[cfg(mobile)]
fn lock_when_away(app: &tauri::AppHandle, event: &tauri::WindowEvent) {
    let (tauri::WindowEvent::Suspended | tauri::WindowEvent::Resumed) = event else { return };
    let visit = app.state::<AppState>().visit.fetch_add(1, Ordering::SeqCst) + 1;
    if matches!(event, tauri::WindowEvent::Resumed) {
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(AWAY).await;
        let state = app.state::<AppState>();
        if state.visit.load(Ordering::SeqCst) == visit {
            let _ = state.lock().await;
        }
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default().plugin(own_pages_only());
    #[cfg(target_os = "android")]
    let app = app.plugin(keybox::android::plugin());
    app
        .setup(|app| {
            let dir = app.path().app_data_dir()?;
            #[cfg(target_os = "android")]
            let keybox = keybox::android::Keystore(app.state::<tauri::plugin::PluginHandle<tauri::Wry>>().inner().clone());
            #[cfg(not(target_os = "android"))]
            let keybox = keybox::Unsealed;
            app.manage(AppState::new(dir, Arc::new(keybox)));
            Ok(())
        })
        .on_window_event(|_window, _event| {
            #[cfg(mobile)]
            lock_when_away(_window.app_handle(), _event);
        })
        .invoke_handler(tauri::generate_handler![
            app_start,
            config_get,
            public_key,
            renew_key,
            unlock,
            app_lock_get,
            app_lock_set,
            read_code,
            connect_probe,
            pin_host_key,
            status,
            widget_snapshot_save,
            chat_open,
            chat_send,
            chat_close,
            forget_computer
        ])
        .run(tauri::generate_context!())
        .expect("omh-mobile failed to start");
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::keybox::Unsealed;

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
    fn only_the_apps_own_pages_open_in_its_window() {
        let own = |u: &str| own_page(&tauri::Url::parse(u).unwrap());
        for page in ["tauri://localhost/index.html", "http://tauri.localhost/chat/phone.html", "https://tauri.localhost/"] {
            assert!(own(page), "{page}");
        }
        for page in ["https://example.com/", "https://tauri.localhost.example.com/", "https://tauri.localhost:8443/", "tauri://elsewhere/",
                     "file:///data/x.html", "javascript:alert(1)", "data:text/html,x", "intent://x"] {
            assert!(!own(page), "{page}");
        }
    }

    #[tokio::test]
    async fn forgetting_the_computer_leaves_nothing_of_it() {
        let d = files::testdir::TestDir::new("forget");
        let app = AppState::new(d.0.clone(), Arc::new(Unsealed));
        let old = public_line_of(&app);
        let host = keys::ensure_key(&d.0.join("host")).unwrap().public_key().clone();
        let link = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        app.check_link(link.clone(), None, |_| async { Ok(host.clone()) }).await.unwrap();
        app.confirm_link(link.clone(), &config::fingerprint(&host)).await.unwrap();
        let status = serde_json::json!({ "schema_version": status::SCHEMA });
        app.save_snapshot(status.clone()).await.unwrap();
        assert!(d.0.join(widget::SNAPSHOT_FILE).exists());
        let opening = app.chat_round.load(Ordering::SeqCst);

        let view = app.forget_computer().await.unwrap();
        assert!(view.link.is_none() && view.pinned_fingerprint.is_none());
        assert_eq!(config::load(&d.0).unwrap(), AppConfig::default());
        assert!(!d.0.join(widget::SNAPSHOT_FILE).exists() && !d.0.join(keys::KEY_FILE).exists());
        assert_eq!(app.save_snapshot(status).await.err().map(|e| e.kind()), Some("not_configured"), "a status that comes after it is not kept");
        assert!(!d.0.join(widget::SNAPSHOT_FILE).exists());
        assert_ne!(app.chat_round.load(Ordering::SeqCst), opening, "a chat that was still opening is not kept");
        assert_ne!(old, public_line_of(&app), "the next computer gets another key");
        app.forget_computer().await.unwrap();
    }

    fn public_line_of(app: &AppState) -> String {
        keys::public_line(app.key().unwrap().as_ref()).unwrap()
    }

    /// A phone whose key opens only while `confirmed`, as the Android Keystore does it.
    #[derive(Default)]
    struct Phone {
        refuses: AtomicBool,
        confirmed: AtomicBool,
        lost: AtomicBool,
        sealed: AtomicU32,
    }
    impl Keybox for Phone {
        fn seal(&self, text: &str, lock: bool) -> Result<String, LinkError> {
            self.sealed.fetch_add(1, Ordering::SeqCst);
            Unsealed.seal(text, lock)
        }
        fn open(&self, sealed: &str) -> Result<String, LinkError> {
            if self.lost.load(Ordering::SeqCst) {
                return Err(LinkError::KeyLost);
            }
            if sealed.starts_with(keybox::LOCKED) && !self.confirmed.swap(false, Ordering::SeqCst) {
                return Err(LinkError::Locked);
            }
            Unsealed.open(sealed)
        }
        fn settled(&self, _lock: bool) -> Result<(), LinkError> {
            Ok(())
        }
        fn confirm(&self, _title: &str) -> Result<(), LinkError> {
            if self.lost.load(Ordering::SeqCst) {
                return Err(LinkError::NoScreenLock);
            }
            if self.refuses.load(Ordering::SeqCst) {
                return Err(LinkError::Locked);
            }
            self.confirmed.store(true, Ordering::SeqCst);
            Ok(())
        }
        fn away_too_long(&self) -> Result<bool, LinkError> {
            Ok(false)
        }
    }

    #[tokio::test]
    async fn the_app_lock_keeps_the_key_until_the_person_unlocks() {
        let d = files::testdir::TestDir::new("lock");
        let phone = Arc::new(Phone::default());
        let app = || AppState::new(d.0.clone(), phone.clone());
        let kind = |e: Option<LinkError>| e.map(|e| e.kind());
        let first = app();
        let line = public_line_of(&first);
        first.lock().await.unwrap();
        assert_eq!(public_line_of(&first), line, "off until it is turned on");

        phone.refuses.store(true, Ordering::SeqCst);
        assert_eq!(kind(first.set_lock(true, String::new()).await.err()), Some("locked"));
        assert!(!keys::lock_is_on(&d.0));
        phone.refuses.store(false, Ordering::SeqCst);
        first.set_lock(true, String::new()).await.unwrap();
        assert!(keys::lock_is_on(&d.0));
        assert_eq!(public_line_of(&first), line, "the person has just unlocked it");
        let sealed = phone.sealed.load(Ordering::SeqCst);
        first.set_lock(true, String::new()).await.unwrap();
        assert_eq!(phone.sealed.load(Ordering::SeqCst), sealed, "on already: the Keystore key stays");

        // a computer that was checked just before the lock
        let host = keys::ensure_key(&d.0.join("host")).unwrap().public_key().clone();
        let link = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        let seen = config::fingerprint(&host);
        first.check_link(link.clone(), None, |_| async { Ok(host.clone()) }).await.unwrap();

        first.lock().await.unwrap();
        for locked in [&first, &app()] {
            assert_eq!(kind(locked.key().err()), Some("locked"));
            assert_eq!(kind(locked.renew_key().err()), Some("locked"));
            assert_eq!(kind(locked.forget_computer().await.err()), Some("locked"));
            assert_eq!(kind(locked.confirm_link(link.clone(), &seen).await.err()), Some("locked"));
            assert_eq!(kind(locked.check_link(link.clone(), None, |_| async { Ok(host.clone()) }).await.err()), Some("locked"));
            assert_eq!(kind(locked.connection().await.err()), Some("locked"));
            assert_eq!(config::load(&d.0).unwrap(), AppConfig::default(), "nothing changes the computer behind the lock");
            assert_eq!(kind(locked.set_lock(false, String::new()).await.err()), Some("locked"));
            phone.refuses.store(true, Ordering::SeqCst);
            assert_eq!(kind(locked.unlock(String::new()).await.err()), Some("locked"));
            assert_eq!(kind(locked.key().err()), Some("locked"));
            phone.refuses.store(false, Ordering::SeqCst);
            locked.unlock(String::new()).await.unwrap();
            assert_eq!(public_line_of(locked), line);
        }

        // the screen lock was removed: Android has thrown the key away, and the app says so
        let after = app();
        phone.lost.store(true, Ordering::SeqCst);
        assert_eq!(kind(after.unlock(String::new()).await.err()), Some("key_lost"));
        assert_eq!(kind(after.key().err()), Some("key_lost"));
        phone.lost.store(false, Ordering::SeqCst);
        first.set_lock(false, String::new()).await.unwrap();
        assert!(!keys::lock_is_on(&d.0));
        assert_eq!(public_line_of(&app()), line);
    }

    #[test]
    fn only_a_lost_key_is_replaced_and_only_when_asked() {
        let d = files::testdir::TestDir::new("renew");
        let app = || AppState::new(d.0.clone(), Arc::new(Unsealed));
        let first = public_line_of(&app());
        let same = app().renew_key().unwrap();
        assert_eq!(keys::public_line(&same).unwrap(), first, "one that opens stays");
        std::fs::write(d.0.join(keys::KEY_FILE), "damaged").unwrap();
        let lost = app();
        assert_eq!(lost.key().err().map(|e| e.kind()), Some("key_lost"));
        assert_eq!(app().key().err().map(|e| e.kind()), Some("key_lost"), "opening the app again changes nothing");
        let new = keys::public_line(lost.renew_key().unwrap().as_ref()).unwrap();
        assert_ne!(new, first);
        assert_eq!(keys::public_line(lost.renew_key().unwrap().as_ref()).unwrap(), new, "a second tap keeps it");
        assert_eq!(public_line_of(&app()), new);
    }

    #[tokio::test]
    async fn checking_a_known_computer_never_changes_the_active_link_until_confirmed() {
        let d = files::testdir::TestDir::new("staged-link");
        let app = AppState::new(d.0.clone(), Arc::new(Unsealed));
        let a = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        let b = Link { label: "laptop".into(), host: "laptop.local".into(), port: 2222, user: "work".into() };
        let ka = keys::ensure_key(&d.0.join("a")).unwrap().public_key().clone();
        let kb = keys::ensure_key(&d.0.join("b")).unwrap().public_key().clone();
        let saved = AppConfig::default().with_link(a.clone()).unwrap()
            .with_pin(PinnedHostKey::new(&a.host, a.port, &ka).unwrap())
            .with_pin(PinnedHostKey::new(&b.host, b.port, &kb).unwrap());
        config::save(&d.0, &saved).unwrap();

        // Cancel a check while the connection is pending. The saved target must never have changed.
        tokio::select! {
            biased;
            _ = app.check_link(b.clone(), None, |_| std::future::pending()) => panic!("probe should still be pending"),
            _ = std::future::ready(()) => assert_eq!(config::load(&d.0).unwrap(), saved),
        }

        // Back after a successful check also needs no compensating write.
        let check = app.check_link(b.clone(), None, |target| {
            assert_eq!(target, Target { host: b.host.clone(), port: b.port, user: b.user.clone() });
            assert_eq!(config::load(&d.0).unwrap(), saved);
            async { Ok(kb.clone()) }
        }).await.unwrap();
        assert_eq!(check.state, hostkey::HostKeyState::Pinned);
        assert_eq!(config::load(&d.0).unwrap(), saved);

        // A failed recheck clears the previous result and leaves the original computer selected.
        assert!(app.check_link(b.clone(), None, |_| async { Err(LinkError::Timeout { what: "checking" }) }).await.is_err());
        assert!(app.confirm_link(b.clone(), &check.fingerprint).await.is_err());
        assert_eq!(config::load(&d.0).unwrap(), saved);

        app.check_link(b.clone(), None, |_| async { Ok(kb.clone()) }).await.unwrap();
        let view = app.confirm_link(b.clone(), &check.fingerprint).await.unwrap();
        assert_eq!(view.link.as_ref(), Some(&b));
        assert_eq!(config::load(&d.0).unwrap(), saved.with_link(b).unwrap());
    }

    #[tokio::test]
    async fn a_code_adds_a_computer_and_never_changes_one() {
        let d = files::testdir::TestDir::new("code");
        let app = AppState::new(d.0.clone(), Arc::new(Unsealed));
        let ours = keys::ensure_key(&d.0.join("a")).unwrap().public_key().clone();
        let theirs = keys::ensure_key(&d.0.join("b")).unwrap().public_key().clone();
        let link = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        let named = [config::fingerprint(&ours)];

        let e = app.check_link(link.clone(), Some(&named), |_| async { Ok(theirs.clone()) }).await.unwrap_err();
        assert_eq!(e.kind(), "code_mismatch");
        assert!(app.confirm_link(link.clone(), &config::fingerprint(&theirs)).await.is_err(), "a refused key cannot be pinned");
        app.check_link(link.clone(), Some(&named), |_| async { Ok(ours.clone()) }).await.unwrap();
        app.confirm_link(link.clone(), &named[0]).await.unwrap();
        let saved = config::load(&d.0).unwrap();

        // the same computer again, then a code that names another key for it, then one for another computer
        app.check_link(link.clone(), Some(&named), |_| async { Ok(ours.clone()) }).await.unwrap();
        let other = [config::fingerprint(&theirs)];
        assert_eq!(app.check_link(link.clone(), Some(&other), |_| async { Ok(theirs.clone()) }).await.unwrap_err().kind(), "code_mismatch");
        assert!(app.confirm_link(link.clone(), &other[0]).await.is_err());
        for l in [Link { host: "elsewhere".into(), ..link.clone() }, Link { port: 23, ..link.clone() }, Link { user: "root".into(), ..link.clone() }] {
            let e = app.check_link(l, Some(&other), |_| async { Err(LinkError::NotPinned) }).await.unwrap_err();
            assert_eq!(e.kind(), "other_computer");
        }
        assert_eq!(config::load(&d.0).unwrap(), saved);
    }

    #[tokio::test]
    async fn confirmation_is_bound_to_the_entire_checked_link_and_fingerprint() {
        let d = files::testdir::TestDir::new("pin-guard");
        let app = AppState::new(d.0.clone(), Arc::new(Unsealed));
        let shown = keys::ensure_key(&d.0.join("a")).unwrap().public_key().clone();
        let other = keys::ensure_key(&d.0.join("b")).unwrap().public_key().clone();
        let link = Link { label: "studio".into(), host: "studio.local".into(), port: 22, user: "me".into() };
        let fp = config::fingerprint(&shown);
        assert!(app.confirm_link(link.clone(), &fp).await.is_err());
        let check = app.check_link(link.clone(), None, |_| async { Ok(shown.clone()) }).await.unwrap();
        assert_eq!(check.state, hostkey::HostKeyState::New);
        for changed in [
            Link { host: "elsewhere".into(), ..link.clone() },
            Link { port: 2222, ..link.clone() },
            Link { user: "work".into(), ..link.clone() },
            Link { label: "wrong".into(), ..link.clone() },
        ] {
            assert!(app.confirm_link(changed, &fp).await.is_err());
        }
        let other_fp = config::fingerprint(&other);
        assert!(app.confirm_link(link.clone(), &other_fp).await.is_err());
        assert_eq!(config::load(&d.0).unwrap(), AppConfig::default());
        app.confirm_link(link.clone(), &fp).await.unwrap();
        assert!(app.confirm_link(link.clone(), &fp).await.is_err(), "confirmation is single-use");

        let changed = app.check_link(link.clone(), None, |_| async { Ok(other.clone()) }).await.unwrap();
        assert_eq!(changed.state, hostkey::HostKeyState::Mismatch);
        assert_eq!(config::load(&d.0).unwrap().pin().unwrap().fingerprint, fp);
        app.confirm_link(link, &other_fp).await.unwrap();
        assert_eq!(config::load(&d.0).unwrap().pin().unwrap().fingerprint, other_fp);
    }

    #[test]
    fn tail_keeps_the_end() {
        assert_eq!(tail(b"  abcdef \n", 3), "def");
        assert_eq!(tail("가나다라".as_bytes(), 2), "다라");
        assert_eq!(tail(b"ab", 10), "ab");
    }
}
