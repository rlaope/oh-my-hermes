//! The updater test rig (BOUNDARY rule 20): the real update paths of `updates.rs` run against a feed made inside the
//! test, without a signed release. Compiled into test builds only (`updates.rs` declares it under
//! `#[cfg(all(test, not(windows)))]`; `tests/test_omher_boundary.py` checks that no production source can point the
//! updater anywhere else): a production build has no address, key, variable, argument or file that changes where the
//! updater looks or which key it trusts.
//!
//! What runs for real: Tauri's updater plugin (a mock app with the plugin registered, its key set to a throwaway one
//! made here) checks a `latest.json` served from a loopback listener in this process, `Updates::fetch` downloads the
//! payload through the plugin (which verifies its minisign signature before it hands the bytes back), Cancel aborts
//! that download, Later and the quit go through `Updates::quit_with` and `quit_install`, and a failed install writes the
//! record that `take_failed` (the next launch's `update_failed`) reads. The one step not run is the platform installer
//! itself (macOS's swap of the `.app`, the AppImage's replace, the Windows installer, which ends the process): the
//! quit's install step is a recorded call here, and it checks the bytes it was handed against the signature as the
//! plugin's own install does first. Restart to update (`update_install`) is not driven: it needs the real window
//! runtime and `session_end::quit_and_save`, and on Windows the installer ends the test process; its order is pinned by
//! the source tests in `updates.rs`. Skip this version is the page's own storage (`omher.update.skip`), covered by
//! `src/sidebar/updateFlow.test.ts`; what the shell decides there is only whether a published version is newer, which
//! `a_check_finds_a_newer_version_and_nothing_else` covers.
//!
//! Not on Windows: a test app there breaks the Windows test binary (see the common brief), and nothing here differs by
//! platform beyond the platform key of the feed.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::Duration;

use ring::rand::SystemRandom;
use ring::signature::{Ed25519KeyPair, KeyPair};
use tauri::test::{mock_builder, mock_context, noop_assets, MockRuntime};
use tauri_plugin_updater::UpdaterExt;

use super::*;

// ---- a throwaway minisign key (the format Tauri's signer writes) ------------------------------------------------------

fn b64(bytes: &[u8]) -> String {
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::new();
    for c in bytes.chunks(3) {
        let n = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        out.push(A[(n >> 18) as usize & 63] as char);
        out.push(A[(n >> 12) as usize & 63] as char);
        out.push(if c.len() > 1 { A[(n >> 6) as usize & 63] as char } else { '=' });
        out.push(if c.len() > 2 { A[n as usize & 63] as char } else { '=' });
    }
    out
}

struct Key {
    pair: Ed25519KeyPair,
    id: [u8; 8],
}

impl Key {
    fn new(id: [u8; 8]) -> Key {
        let doc = Ed25519KeyPair::generate_pkcs8(&SystemRandom::new()).unwrap();
        Key { pair: Ed25519KeyPair::from_pkcs8(doc.as_ref()).unwrap(), id }
    }

    /// The public key as `tauri.conf.json` pins it: base64 of the `minisign.pub` text.
    fn pubkey(&self) -> String {
        let mut bin = b"Ed".to_vec();
        bin.extend_from_slice(&self.id);
        bin.extend_from_slice(self.pair.public_key().as_ref());
        b64(format!("untrusted comment: minisign public key: rig\n{}\n", b64(&bin)).as_bytes())
    }

    /// A signature over `data` as `latest.json` carries it: base64 of the `.sig` text.
    fn sign(&self, data: &[u8]) -> String {
        let sig = self.pair.sign(data);
        let mut bin = b"Ed".to_vec();
        bin.extend_from_slice(&self.id);
        bin.extend_from_slice(sig.as_ref());
        let trusted = "timestamp:0\tfile:omher-rig.tar.gz";
        let mut global = sig.as_ref().to_vec();
        global.extend_from_slice(trusted.as_bytes());
        let global = self.pair.sign(&global);
        b64(format!("untrusted comment: signature from rig\n{}\ntrusted comment: {trusted}\n{}\n", b64(&bin), b64(global.as_ref())).as_bytes())
    }
}

// ---- the loopback feed -----------------------------------------------------------------------------------------------

struct Feed {
    addr: SocketAddr,
    /// The payload's reader went away before the whole payload was sent.
    dropped: Arc<AtomicBool>,
    /// Payload requests served.
    served: Arc<AtomicU64>,
    /// A slow feed sends half the payload, then waits for this before the rest.
    go_on: Mutex<Option<mpsc::Sender<()>>>,
}

impl Feed {
    fn url(&self, path: &str) -> String {
        format!("http://{}/{path}", self.addr)
    }

    /// Serve `latest.json` announcing `version` with `payload` at `/payload` signed by `signature` (filled in for the
    /// listener's own address), and the payload itself; `slow` holds back its second half until `go_on`.
    fn start(version: &str, payload: Vec<u8>, signature: String, slow: bool) -> Feed {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        let os = if cfg!(target_os = "macos") { "darwin" } else { "linux" };
        let mut platforms = serde_json::Map::new();
        for arch in ["x86_64", "aarch64", "i686", "armv7", "riscv64"] {
            platforms.insert(format!("{os}-{arch}"), serde_json::json!({ "signature": signature, "url": format!("http://{addr}/payload") }));
        }
        let manifest = serde_json::json!({ "version": version, "notes": "rig", "pub_date": "2026-11-29T00:00:00Z", "platforms": platforms }).to_string();
        let dropped = Arc::new(AtomicBool::new(false));
        let served = Arc::new(AtomicU64::new(0));
        let (tx, rx) = mpsc::channel::<()>();
        let (d, s) = (Arc::clone(&dropped), Arc::clone(&served));
        std::thread::spawn(move || {
            for conn in listener.incoming() {
                let Ok(mut conn) = conn else { continue };
                let path = request_path(&mut conn);
                if path == "/latest.json" {
                    respond(&mut conn, "application/json", manifest.as_bytes());
                } else if path == "/payload" {
                    s.fetch_add(1, Ordering::SeqCst);
                    if !slow {
                        respond(&mut conn, "application/octet-stream", &payload);
                        continue;
                    }
                    let half = payload.len() / 2;
                    let head = format!("HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", payload.len());
                    let _ = conn.write_all(head.as_bytes()).and_then(|_| conn.write_all(&payload[..half])).and_then(|_| conn.flush());
                    // the reader going away shows as the end of its side of the connection
                    let _ = conn.set_read_timeout(Some(Duration::from_secs(10)));
                    let mut one = [0u8; 1];
                    // (a read that only timed out is not that)
                    let gone = match conn.read(&mut one) {
                        Ok(0) => true,
                        Ok(_) => false,
                        Err(e) => !matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut),
                    };
                    d.store(gone, Ordering::SeqCst);
                    let _ = rx.recv_timeout(Duration::from_secs(10));
                    let _ = conn.write_all(&payload[half..]);
                } else {
                    let _ = conn.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                }
            }
        });
        Feed { addr, dropped, served, go_on: Mutex::new(Some(tx)) }
    }
}

impl Drop for Feed {
    fn drop(&mut self) {
        if let Some(tx) = self.go_on.lock().unwrap().take() {
            let _ = tx.send(());
        }
    }
}

fn request_path(conn: &mut TcpStream) -> String {
    let _ = conn.set_read_timeout(Some(Duration::from_secs(5)));
    let mut got = Vec::new();
    let mut buf = [0u8; 1024];
    while !got.windows(4).any(|w| w == b"\r\n\r\n") {
        match conn.read(&mut buf) {
            Ok(0) | Err(_) => break,
            Ok(n) => got.extend_from_slice(&buf[..n]),
        }
    }
    let text = String::from_utf8_lossy(&got);
    text.split_whitespace().nth(1).unwrap_or("").to_string()
}

fn respond(conn: &mut TcpStream, kind: &str, body: &[u8]) {
    let head = format!("HTTP/1.1 200 OK\r\nContent-Type: {kind}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len());
    let _ = conn.write_all(head.as_bytes()).and_then(|_| conn.write_all(body)).and_then(|_| conn.flush());
}

// ---- the app the plugin needs, and its check ---------------------------------------------------------------------------

/// A mock app (version 0.1.0) with the updater plugin registered and `pubkey` as its key.
fn app(pubkey: &str) -> tauri::App<MockRuntime> {
    let mut ctx = mock_context(noop_assets());
    ctx.config_mut().plugins.0.insert("updater".into(), serde_json::json!({ "pubkey": pubkey, "endpoints": [] }));
    mock_builder().plugin(tauri_plugin_updater::Builder::new().build()).build(ctx).unwrap()
}

/// The plugin's own check against the rig's feed (no proxy: the loopback listener is reached directly).
fn check(app: &tauri::App<MockRuntime>, feed: &Feed) -> Option<Update> {
    let exe = std::env::temp_dir().join("omher-rig.app").join("Contents").join("MacOS").join("omher");
    let updater = app
        .updater_builder()
        .endpoints(vec![feed.url("latest.json").parse().unwrap()])
        .unwrap()
        .executable_path(exe)
        .no_proxy()
        .build()
        .unwrap();
    tauri::async_runtime::block_on(updater.check()).unwrap()
}

fn payload() -> Vec<u8> {
    (0..600 * 1024u32).map(|i| (i * 31 % 251) as u8).collect()
}

fn home(tag: &str) -> PathBuf {
    let h = std::env::temp_dir().join(format!("omher-rig-{tag}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&h);
    std::fs::create_dir_all(&h).unwrap();
    h
}

/// A feed, an app that trusts `key`, and the update its check found, downloaded and held by `updates`.
fn held(key: &Key, updates: &Updates) -> (Feed, Vec<u8>) {
    let bytes = payload();
    let feed = Feed::start("9.9.9", bytes.clone(), key.sign(&bytes), false);
    let app = app(&key.pubkey());
    let update = check(&app, &feed).expect("a newer version");
    tauri::async_runtime::block_on(updates.fetch(update, |_| {})).expect("downloaded and verified");
    (feed, bytes)
}

// ---- the paths -----------------------------------------------------------------------------------------------------------

#[test]
fn a_check_finds_a_newer_version_and_nothing_else() {
    let key = Key::new(*b"rigkey01");
    let bytes = payload();
    let newer = Feed::start("9.9.9", bytes.clone(), key.sign(&bytes), false);
    let app = app(&key.pubkey());
    let update = check(&app, &newer).expect("9.9.9 is newer than 0.1.0");
    assert_eq!(update.version, "9.9.9");
    assert_eq!(update.current_version, "0.1.0");
    // the update a check makes is one `update_download` takes: no proxy, no extra header, this system's target
    assert!(plain_check(update.proxy.is_some(), update.headers.len(), &update.target, std::env::consts::OS));
    // the same version, or an older one, is no update
    for v in ["0.1.0", "0.0.9"] {
        let same = Feed::start(v, bytes.clone(), key.sign(&bytes), false);
        assert!(check(&app, &same).is_none(), "{v}");
    }
    // a check downloads nothing
    assert_eq!(newer.served.load(Ordering::SeqCst), 0);
}

#[test]
fn a_download_is_held_verified_and_reported_as_it_goes() {
    let key = Key::new(*b"rigkey02");
    let updates = Updates::new(Mode::Full);
    let bytes = payload();
    let feed = Feed::start("9.9.9", bytes.clone(), key.sign(&bytes), false);
    let app = app(&key.pubkey());
    let update = check(&app, &feed).unwrap();
    let seen = Arc::new(Mutex::new(Vec::<Progress>::new()));
    let s = Arc::clone(&seen);
    tauri::async_runtime::block_on(updates.fetch(update, move |p| s.lock().unwrap().push(p))).unwrap();
    assert_eq!(updates.stash.held(|h| (h.update.version.clone(), h.bytes.clone())), Some(("9.9.9".into(), bytes.clone())));
    let seen = seen.lock().unwrap();
    assert_eq!(seen.last(), Some(&Progress { done: bytes.len() as u64, total: Some(bytes.len() as u64) }));
    assert!(seen.windows(2).all(|w| w[1].done - w[0].done >= PROGRESS_STEP || w[1].done == bytes.len() as u64));
}

#[test]
fn a_bad_signature_is_refused_and_nothing_is_held() {
    let trusted = Key::new(*b"rigkey03");
    // another key under the same key id: the signature checks out against nothing omher trusts
    let other = Key::new(*b"rigkey03");
    let bytes = payload();
    let app = app(&trusted.pubkey());
    for (what, feed) in [
        ("signed by another key", Feed::start("9.9.9", bytes.clone(), other.sign(&bytes), false)),
        ("a payload changed after signing", Feed::start("9.9.9", bytes.iter().map(|b| b ^ 1).collect(), trusted.sign(&bytes), false)),
    ] {
        let updates = Updates::new(Mode::Full);
        let update = check(&app, &feed).expect("the check itself is unsigned and finds it");
        let err = tauri::async_runtime::block_on(updates.fetch(update, |_| {})).expect_err(what);
        assert!(err.to_lowercase().contains("signature"), "{what}: {err}");
        assert_eq!(updates.stash.held(|h| h.update.version.clone()), None, "{what}");
        assert!(!updates.later(), "{what}: nothing to install at quit");
        assert!(updates.stash.take_for_quit().is_none());
    }
}

#[test]
fn a_late_download_handle_cannot_outlive_cancel_or_replace_a_newer_download() {
    // A never-ending transfer drops its sender only when aborted. Deliver its handle after Cancel or a
    // replacement, making the first-progress race deterministic without relying on thread timing.
    fn transfer() -> (AbortHandle, mpsc::Receiver<()>) {
        let (tx, rx) = mpsc::channel();
        let task = tauri::async_runtime::spawn(async move {
            let _keep = tx;
            std::future::pending::<()>().await;
        });
        (task.inner().abort_handle(), rx)
    }
    let stopped = |rx: mpsc::Receiver<()>| {
        assert_eq!(rx.recv_timeout(Duration::from_secs(5)), Err(mpsc::RecvTimeoutError::Disconnected));
    };

    let updates = Updates::new(Mode::Full);
    let n = updates.stash.begin();
    let (first, closed) = transfer();
    updates.cancel();
    updates.register_download(n, first);
    stopped(closed);

    let n = updates.stash.begin();
    let (old, old_closed) = transfer();
    let newer = updates.stash.begin();
    let (current, current_closed) = transfer();
    updates.register_download(newer, current);
    updates.register_download(n, old);
    stopped(old_closed);
    assert_eq!(current_closed.try_recv(), Err(mpsc::TryRecvError::Empty));
    updates.cancel();
    stopped(current_closed);
}

#[test]
fn a_download_cancelled_midway_stops_and_leaves_nothing() {
    let key = Key::new(*b"rigkey04");
    let updates = Updates::new(Mode::Full);
    let bytes = payload();
    let feed = Feed::start("9.9.9", bytes.clone(), key.sign(&bytes), true);
    let app = app(&key.pubkey());
    let update = check(&app, &feed).unwrap();
    let (tx, rx) = mpsc::channel::<u64>();
    let (u, len) = (&updates, bytes.len() as u64);
    let started = std::time::Instant::now();
    let got = std::thread::scope(|scope| {
        scope.spawn(move || {
            // the first bytes arrived: Cancel, as the page's button does (`update_cancel`)
            let done = rx.recv_timeout(Duration::from_secs(10)).expect("the download started");
            assert!(done < len, "cancelled midway");
            u.cancel();
        });
        let tx = Mutex::new(tx);
        tauri::async_runtime::block_on(updates.fetch(update, move |p| {
            let _ = tx.lock().unwrap().send(p.done);
        }))
    });
    assert_eq!(got, Err::<(), String>("cancelled".into()));
    // Cancel ends the download at once; it does not wait for the rest (the feed holds it back for 10 s)
    assert!(started.elapsed() < Duration::from_secs(5), "{:?}", started.elapsed());
    assert_eq!(updates.stash.held(|h| h.update.version.clone()), None);
    assert!(!updates.later());
    // the download really stopped: its connection went away before the rest was sent
    for _ in 0..100 {
        if feed.dropped.load(Ordering::SeqCst) {
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    assert!(feed.dropped.load(Ordering::SeqCst), "the reader left the connection");
    // a download after it starts from nothing and holds the new one
    let fresh = Feed::start("9.9.9", bytes.clone(), key.sign(&bytes), false);
    let again = check(&app, &fresh).unwrap();
    tauri::async_runtime::block_on(updates.fetch(again, |_| {})).unwrap();
    assert_eq!(updates.stash.held(|h| h.bytes.len()), Some(bytes.len()));
}

#[test]
fn later_then_the_persons_quit_installs_the_held_bytes_once() {
    let key = Key::new(*b"rigkey05");
    let updates = Updates::new(Mode::Full);
    let (_feed, bytes) = held(&key, &updates);
    let home = home("later");
    // without Later a quit installs nothing and keeps the update for later
    let calls = Mutex::new(Vec::<(String, usize)>::new());
    updates.quit_with(false, Some(&home), |_| panic!("no Later, no install"));
    assert!(updates.stash.held(|_| ()).is_some());
    assert!(updates.later(), "Later (`update_at_quit`)");
    updates.quit_with(false, Some(&home), |h| {
        // where the platform's installer would run: the bytes it is handed are the verified ones
        h.update.verify(&h.bytes)?;
        calls.lock().unwrap().push((h.update.version.clone(), h.bytes.len()));
        Ok(())
    });
    assert_eq!(*calls.lock().unwrap(), vec![("9.9.9".to_string(), bytes.len())]);
    updates.quit_with(false, Some(&home), |_| panic!("installed once"));
    assert_eq!(take_failed(&home), None, "a good install leaves no record");
    let _ = std::fs::remove_dir_all(&home);
}

#[test]
fn later_then_the_operating_system_ending_the_session_installs_nothing() {
    let key = Key::new(*b"rigkey06");
    let updates = Updates::new(Mode::Full);
    let _feed = held(&key, &updates);
    let home = home("osend");
    assert!(updates.later());
    // a logoff, restart or shutdown (`session_end::ended_by_os`)
    updates.quit_with(true, Some(&home), |_| panic!("never as the session ends"));
    assert_eq!(updates.stash.held(|_| ()), None, "the bytes go with the process; the next launch downloads again");
    assert_eq!(take_failed(&home), None, "and leaves no failure record");
    let _ = std::fs::remove_dir_all(&home);
}

#[test]
fn a_copy_that_may_ask_for_a_password_never_installs_at_quit() {
    let key = Key::new(*b"rigkey07");
    let updates = Updates::new(Mode::Restart);
    let _feed = held(&key, &updates);
    assert!(!updates.later(), "Later is refused: an MSI or a macOS app the person cannot write");
    updates.quit_with(false, None, |_| panic!("no install at quit in restart mode"));
    assert!(updates.stash.held(|_| ()).is_some(), "still held for Restart to update");
}

#[test]
fn a_failed_install_at_quit_leaves_the_record_the_next_launch_reads_once() {
    let key = Key::new(*b"rigkey08");
    let updates = Updates::new(Mode::Full);
    let _feed = held(&key, &updates);
    let home = home("failed");
    assert!(updates.later());
    let target = home.join("Applications").join("omher.app");
    updates.quit_with(false, Some(&home), |_| {
        Err(tauri_plugin_updater::Error::Io(std::io::Error::new(std::io::ErrorKind::PermissionDenied, format!("cannot replace {}\nmore", target.display()))))
    });
    // the next launch (`update_failed`) reads it once and removes it
    let f = take_failed(&home).expect("the record");
    assert_eq!((f.version.as_str(), f.code.as_str()), ("9.9.9", "permission"));
    assert_eq!(f.message, "cannot replace ~/Applications/omher.app");
    assert_eq!(take_failed(&home), None, "read once");
    let _ = std::fs::remove_dir_all(&home);
}
