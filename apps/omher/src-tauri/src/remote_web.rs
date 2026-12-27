//! Remote web mode: this app runs on a server (or alongside the desktop window with
//! `OMHER_REMOTE_COEXIST=1`) and serves its page to phone browsers through `remote/server.mjs`.
//!
//! With `OMHER_REMOTE_RELAY` set to the relay's loopback address and host token
//! (`ws://127.0.0.1:<port>/relay?token=<host token>`), either:
//! - Headless mode (default): the main window loads `remote-host.html` and runs `remote/host.js`.
//! - Coexist mode (`OMHER_REMOTE_COEXIST=1`): the main desktop window stays untouched while a
//!   hidden `"remote-host"` webview window runs `remote-host.html` + `remote/host.js`, and
//!   `phone_gate` holds calls from `"remote-host"` to `remote/phone-allow.json`.

use tauri::utils::config::{WebviewUrl, WindowConfig};
use tauri::{AppHandle, Manager, Runtime, WebviewWindowBuilder};

use crate::peers::{PeerStatus, Peers};

const ENV: &str = "OMHER_REMOTE_RELAY";
const COEXIST_ENV: &str = "OMHER_REMOTE_COEXIST";
pub const HOST_WINDOW_LABEL: &str = "remote-host";
const HOST_PAGE: &str = "remote-host.html";
const WIRE_JS: &str = include_str!("../../remote/wire.js");
const HOST_JS: &str = include_str!("../../remote/host.js");

/// The relay address `value` names, when it is one this mode accepts: a `ws://` address on 127.0.0.1 that carries
/// a token. The server's webview joins only a relay on this machine; anything else is refused, not tried.
fn relay_of(value: Option<&str>) -> Result<Option<String>, String> {
    let Some(v) = value.map(str::trim).filter(|v| !v.is_empty()) else { return Ok(None) };
    let rest = v.strip_prefix("ws://127.0.0.1:").ok_or_else(|| format!("{ENV} must start with ws://127.0.0.1:"))?;
    let port_end = rest.find('/').unwrap_or(rest.len());
    if rest[..port_end].parse::<u16>().is_err() {
        return Err(format!("{ENV} has no valid port"));
    }
    if !rest[port_end..].contains("token=") {
        return Err(format!("{ENV} carries no token"));
    }
    Ok(Some(v.to_string()))
}

struct Mode {
    relay: Option<String>,
    coexist: bool,
}

fn mode() -> &'static Mode {
    static MODE: std::sync::OnceLock<Mode> = std::sync::OnceLock::new();
    MODE.get_or_init(|| {
        let relay = match relay_of(std::env::var(ENV).ok().as_deref()) {
            Ok(r) => r,
            Err(e) => {
                eprintln!("omher: remote web mode is off: {e}");
                None
            }
        };
        let coexist = relay.is_some()
            && std::env::var(COEXIST_ENV)
                .ok()
                .map(|v| v.trim() == "1" || v.trim().eq_ignore_ascii_case("true"))
                .unwrap_or(false);
        Mode { relay, coexist }
    })
}

/// The relay address from the environment, once per process. A malformed value is reported and leaves the mode off.
fn relay() -> Option<&'static str> {
    mode().relay.as_deref()
}

/// Cache remote web mode at single-threaded startup before env vars are stripped.
pub fn cache() {
    let _ = mode();
}

/// The initialization script for the server's webview: the relay address, then wire.js and host.js.
fn host_script_for(relay: &str) -> String {
    // serde_json escapes the address as a JS string literal, so nothing in it can end the statement.
    let relay = serde_json::to_string(relay).expect("a string serializes");
    format!("window.__OMHER_RELAY__={relay};\n{WIRE_JS}\n{HOST_JS}")
}

/// Whether remote web mode is active for this process (`OMHER_REMOTE_RELAY` is valid).
pub fn is_on() -> bool {
    relay().is_some()
}

/// Whether remote web mode runs in a hidden host window alongside the normal desktop window.
pub fn is_coexist() -> bool {
    mode().coexist
}

/// Whether remote web mode owns the main window (headless server mode).
pub fn is_headless() -> bool {
    is_on() && !is_coexist()
}

/// Whether an invoke coming from webview `label` is a phone-originated relay call that must be
/// held to `remote/phone-allow.json` (`phone_gate`).
pub fn is_phone_webview(label: &str) -> bool {
    (is_headless() && label == "main") || (is_coexist() && label == HOST_WINDOW_LABEL)
}

// Local row numbers start at one in every browser. These keys partition files for
// the same authenticated operator. The prefix is not an authentication credential.
pub fn storage_scope(value: &str) -> bool {
    value.strip_prefix('w').is_some_and(random_id)
}

fn random_id(value: &str) -> bool {
    value.len() == 32 && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

pub fn storage_key(value: &str) -> Option<(&str, &str)> {
    let (scope, key) = value.split_once('-')?;
    storage_scope(scope).then_some((scope, key))
}

pub fn row_key(key: &str) -> bool {
    key.strip_prefix('r').is_some_and(crate::term_link::is_link_id)
}

pub fn panel_file_key(key: &str) -> bool {
    key.strip_prefix('p').is_some_and(random_id)
}

/// Check again at the Rust command boundary. An old tab cannot mutate desktop
/// records by sending an unqualified key to the new host.
pub fn check_storage_mode(key: &str) -> Result<(), String> {
    if is_coexist() {
        return Ok(());
    }
    if is_on() == storage_key(key).is_some() {
        Ok(())
    } else {
        Err("terminal storage changed, reload this page".into())
    }
}

/// The main window's config, pointed at the empty host page in headless remote web mode.
pub fn main_conf(mut conf: WindowConfig) -> WindowConfig {
    if is_headless() {
        conf.url = WebviewUrl::App(HOST_PAGE.into());
    }
    conf
}

/// `b` with the host script added in headless remote web mode, and unchanged otherwise.
pub fn host_script<'a, R: Runtime, M: Manager<R>>(
    b: WebviewWindowBuilder<'a, R, M>,
) -> WebviewWindowBuilder<'a, R, M> {
    if is_headless() {
        if let Some(r) = relay() {
            return b.initialization_script(host_script_for(r));
        }
    }
    b
}

/// In desktop-coexist mode (`OMHER_REMOTE_COEXIST=1`), create the hidden `"remote-host"` webview
/// window that joins the local relay while leaving the visible desktop `"main"` window intact.
pub fn spawn_coexist_host<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<()> {
    if !is_coexist() {
        return Ok(());
    }
    let Some(r) = relay() else { return Ok(()) };
    WebviewWindowBuilder::new(app, HOST_WINDOW_LABEL, WebviewUrl::App(HOST_PAGE.into()))
        .title("omher remote host")
        .visible(false)
        .skip_taskbar(true)
        .initialization_script(host_script_for(r))
        .build()?;
    Ok(())
}

/// One SSH link's state as a call into the host page (`__OMHER_PEERS__`, host.js), with what attaching it needs.
fn peer_script(st: &PeerStatus) -> String {
    let link = serde_json::json!({ "id": st.id, "label": st.label, "host": st.host, "state": st.state, "url": st.url });
    format!("window.__OMHER_PEERS__?.({link});")
}

/// Headless mode has no desktop window to attach the SSH links to the bridge, so its host page does. It is told each
/// link's state here and not by a command: `phone_gate` refuses `peers_list` and `peers_watch` in that webview, and a
/// phone never hears a link's address or token.
pub fn feed_links<R: Runtime>(app: &AppHandle<R>, peers: &Peers) {
    if !is_headless() {
        return;
    }
    let app = app.clone();
    peers.watch(std::sync::Arc::new(move |st| tell_host(&app, &st)));
}

/// The links as they stand, for a host page that has just loaded.
pub fn tell_links<R: Runtime>(app: &AppHandle<R>, peers: &Peers) {
    if is_headless() {
        peers.statuses().iter().for_each(|st| tell_host(app, st));
    }
}

fn tell_host<R: Runtime>(app: &AppHandle<R>, st: &PeerStatus) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.eval(peer_script(st));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_links_state_is_one_call_whose_text_cannot_leave_its_literal() {
        let st = PeerStatus {
            id: "mac".into(),
            label: "Mac \"mini\"\u{2028});alert(1)//".into(),
            host: "mini".into(),
            port: None,
            mode: crate::peers::PeerMode::Hermes,
            bootstrap: crate::peers::Bootstrap::Posix,
            state: "connected",
            url: Some("ws://127.0.0.1:9/?token=ab".into()),
            kind: None,
            reason: String::new(),
            attempt: 0,
            connected_at: None,
            retry_at: None,
            events: Vec::new(),
        };
        let js = peer_script(&st);
        let json = js.strip_prefix("window.__OMHER_PEERS__?.(").and_then(|s| s.strip_suffix(");")).expect("one call");
        let v: serde_json::Value = serde_json::from_str(json).expect("one JSON value");
        assert_eq!(v["label"], "Mac \"mini\"\u{2028});alert(1)//");
        assert_eq!((v["id"].as_str(), v["state"].as_str()), (Some("mac"), Some("connected")));
        assert_eq!(v["url"], "ws://127.0.0.1:9/?token=ab");
    }

    #[test]
    fn web_storage_names_are_single_components_from_one_browser() {
        let owner = "w0123456789abcdef0123456789abcdef";
        assert!(storage_scope(owner));
        assert!(row_key("rabcdefgh23"));
        assert!(panel_file_key("p0123456789abcdef0123456789abcdef"));
        for bad in ["", "w", "w0123456789abcdef0123456789abcde/", "w0123456789abcdef0123456789abcdeA"] {
            assert!(!storage_scope(bad));
        }
        for bad in ["rabcdefgh2/", "rabcdefgh21", "s1", "rabcdefgh23/..", "p.", "p123"] {
            assert!(!row_key(bad) && !panel_file_key(bad));
        }
    }

    #[test]
    fn takes_only_a_tokened_relay_on_this_machine() {
        assert_eq!(relay_of(None), Ok(None));
        assert_eq!(relay_of(Some("  ")), Ok(None));
        assert_eq!(
            relay_of(Some("ws://127.0.0.1:8797/relay?token=abc")),
            Ok(Some("ws://127.0.0.1:8797/relay?token=abc".into()))
        );
        for bad in [
            "wss://omher.example/relay?token=abc",
            "ws://localhost:8797/relay?token=abc",
            "ws://10.0.0.2:8797/relay?token=abc",
            "ws://127.0.0.1.evil.example:8797/relay?token=abc",
            "ws://127.0.0.1:port/relay?token=abc",
            "ws://127.0.0.1:8797/relay",
        ] {
            assert!(relay_of(Some(bad)).is_err(), "{bad}");
        }
    }

    #[test]
    fn the_script_sets_the_relay_as_a_string_literal_before_wire_and_host() {
        let s = host_script_for("ws://127.0.0.1:1/relay?token=a\"b</script>");
        assert!(s.starts_with("window.__OMHER_RELAY__=\"ws://127.0.0.1:1/relay?token=a\\\"b</script>\";\n"));
        let wire = s.find("const OmherWire").expect("wire.js");
        let host = s.find("window.__OMHER_RELAY_HOST__").expect("host.js");
        assert!(wire < host, "wire.js defines what host.js uses");
    }

    #[test]
    fn the_host_page_is_built_with_the_app() {
        let page = include_str!("../../public/remote-host.html");
        assert!(page.contains("<!doctype html>"), "an empty page, not omher's");
        assert!(!page.contains("src/main.tsx"), "omher's page must not run on the server in remote web mode");
    }
}
