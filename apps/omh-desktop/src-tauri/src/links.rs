//! Open only a user-selected web link. The guest never gets a Desktop command,
//! attachment grant, app event, arbitrary launcher, or persistent web profile.
use serde_json::{json, Value};
use std::{
    net::IpAddr,
    sync::atomic::{AtomicU64, Ordering},
};
use tauri::{
    webview::{NewWindowResponse, PermissionResponse},
    AppHandle, Emitter, Manager, Url, WebviewUrl, WebviewWindowBuilder, Window, WindowEvent,
};

pub(crate) const PREVIEW: &str = "link-preview-";
const MAX_PREVIEWS: usize = 12;
static NEXT_WINDOW: AtomicU64 = AtomicU64::new(0);
const INVALID: &str = "Choose a public HTTP or HTTPS link, or a local development server.";

type Invoke = tauri::ipc::Invoke<tauri::Wry>;

pub fn main_only(
    handler: impl Fn(Invoke) -> bool + Send + Sync + 'static,
) -> impl Fn(Invoke) -> bool + Send + Sync {
    move |request| request.message.webview_ref().label() == "main" && handler(request)
}

pub fn main_navigation(url: &Url) -> bool {
    matches!(
        (url.scheme(), url.host_str()),
        ("tauri", Some("localhost")) | ("http" | "https", Some("tauri.localhost"))
    ) && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none()
}

// Keep the chat's attachment picker restricted to drops in the main window.
// A remaining preview must not keep the adapter alive when Desktop closes.
pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if window.label() != "main" {
        return;
    }
    crate::window_state::on_window_event(window, event);
    match event {
        WindowEvent::CloseRequested { api, .. } => {
            if crate::should_intercept_close(window.app_handle()) {
                api.prevent_close();
                let _ = window.emit("desktop-close-requested", ());
            }
        }
        WindowEvent::Destroyed => {
            window
                .app_handle()
                .state::<crate::preview::PreviewState>()
                .shutdown();
            window
                .app_handle()
                .state::<crate::media_stream::MediaStreamState>()
                .shutdown();
            for (label, preview) in window.webview_windows() {
                if label.starts_with(PREVIEW) {
                    let _ = preview.destroy();
                }
            }
        }
        _ => crate::attachments::on_window_event(window, event),
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Destination {
    Public,
    Loopback,
}

// This checks navigation destinations, including redirects. It is not a DNS
// filter or a firewall for the page's subresources.
fn destination(url: &Url) -> Option<Destination> {
    if !matches!(url.scheme(), "http" | "https")
        || !url.username().is_empty()
        || url.password().is_some()
        || url.port() == Some(0)
    {
        return None;
    }
    let host = url.host_str()?.trim_end_matches('.');
    if matches!(host, "localhost" | "127.0.0.1" | "[::1]") {
        return Some(Destination::Loopback);
    }
    let public = match host.trim_matches(['[', ']']).parse::<IpAddr>() {
        Ok(IpAddr::V4(ip)) => {
            let [a, b, c, _] = ip.octets();
            !ip.is_loopback()
                && !ip.is_private()
                && !ip.is_link_local()
                && !ip.is_multicast()
                && !ip.is_broadcast()
                && a != 0
                && !(a == 100 && (b & 0xc0) == 64) // RFC 6598 CGNAT / Tailscale
                && !(a == 192 && b == 0 && (c == 0 || c == 2)) // IETF protocol / TEST-NET-1
                && !(a == 198 && (b == 18 || b == 19)) // Benchmarking
                && !(a == 198 && b == 51 && c == 100) // TEST-NET-2
                && !(a == 203 && b == 0 && c == 113) // TEST-NET-3
                && a < 240 // Reserved / future use
        }
        Ok(IpAddr::V6(ip)) => {
            let seg = ip.segments();
            (seg[0] & 0xe000 == 0x2000)
                && seg[0] != 0x2002 // 6to4
                && !(seg[0] == 0x2001 && seg[1] == 0x0000) // Teredo
                && !(seg[0] == 0x2001 && seg[1] == 0x0db8) // Documentation
        }
        Err(_) => {
            host.contains('.')
                && !host.ends_with(".localhost")
                && !host.ends_with(".local")
                && !host.ends_with(".ts.net")
                && !host.ends_with(".internal")
                && !host.ends_with(".lan")
                && !host.ends_with(".home.arpa")
                && host.split('.').all(|part| !part.is_empty())
        }
    };
    public.then_some(Destination::Public)
}

fn parse_link(raw: &str) -> Result<Url, &'static str> {
    if raw.len() > 8192 || raw.contains(['\\', ' ']) || raw.chars().any(char::is_control) {
        return Err(INVALID);
    }
    // The URL parser can otherwise turn a malformed authority into a host,
    // remove empty credentials, or normalize shortened IPv4 to loopback.
    let (_, rest) = raw.split_once("://").ok_or(INVALID)?;
    let authority = rest.split(['/', '?', '#']).next().ok_or(INVALID)?;
    if authority.is_empty() || authority.contains('@') {
        return Err(INVALID);
    }
    let url = Url::parse(raw).map_err(|_| INVALID)?;
    if destination(&url).ok_or(INVALID)? == Destination::Loopback {
        let host = url.host_str().ok_or(INVALID)?;
        let authority = authority.to_ascii_lowercase();
        if authority != host && !authority.starts_with(&format!("{host}:")) {
            return Err(INVALID);
        }
    }
    Ok(url)
}

fn allowed_navigation(initial: &Url, next: &Url) -> bool {
    match (destination(initial), destination(next)) {
        (Some(Destination::Public), Some(Destination::Public)) => true,
        (Some(Destination::Loopback), Some(Destination::Loopback)) => {
            initial.origin() == next.origin()
        }
        _ => false,
    }
}

fn preview_title(url: &Url) -> String {
    // Never let the site choose the native title or reveal query parameters.
    format!("{} — Web preview", url.origin().ascii_serialization())
}

fn preview(app: &AppHandle, url: Url) -> Result<(), &'static str> {
    let open_previews = app
        .webview_windows()
        .keys()
        .filter(|label| label.starts_with(PREVIEW))
        .count();
    if open_previews >= MAX_PREVIEWS {
        return Err("Close an existing preview window before opening another.");
    }
    let label = format!("{PREVIEW}{}", NEXT_WINDOW.fetch_add(1, Ordering::Relaxed));
    WebviewWindowBuilder::new(app, label, WebviewUrl::External(url.clone()))
        .title(preview_title(&url))
        .inner_size(1070.0, 760.0)
        .min_inner_size(360.0, 300.0)
        .incognito(true)
        .devtools(false)
        .on_navigation(move |next| allowed_navigation(&url, next))
        .on_new_window(|_, _| NewWindowResponse::Deny)
        .on_download(|_, _| false)
        .on_permission_request(|_, _| PermissionResponse::Deny)
        .on_page_load(|view, page| {
            if destination(page.url()).is_some() {
                let _ = view.set_title(&preview_title(page.url()));
            }
        })
        .build()
        .map_err(|_| "Could not open a private preview. Try opening this link in a browser.")?;
    Ok(())
}

#[cfg(any(target_os = "macos", target_os = "linux"))]
fn open_external(url: &Url, aside: bool) -> Result<(), &'static str> {
    use std::process::{Command, Stdio};
    #[cfg(target_os = "macos")]
    let mut open = Command::new("/usr/bin/open");
    #[cfg(target_os = "linux")]
    let mut open = if std::path::Path::new("/usr/bin/xdg-open").is_file() {
        Command::new("/usr/bin/xdg-open")
    } else {
        Command::new("xdg-open")
    };
    #[cfg(target_os = "linux")]
    {
        crate::runtime::host_env(&mut open);
        open.current_dir("/");
    }
    if aside {
        #[cfg(target_os = "macos")]
        {
            const ASIDE: &str = "/Applications/Aside.app";
            if !std::path::Path::new(ASIDE).is_dir() {
                return Err(
                    "Aside is unavailable. Choose a different link destination in Settings.",
                );
            }
            open.args(["-a", ASIDE]);
        }
        #[cfg(not(target_os = "macos"))]
        return Err("Opening links in Aside is available on macOS.");
    }
    open.arg(url.as_str())
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    #[cfg(target_os = "linux")]
    {
        // Do not wait for xdg-open; on desktop environments that spawn a new
        // browser process, waiting blocks until the user closes the browser.
        open.spawn()
            .map(|_| ())
            .map_err(|_| "Could not open the selected browser. Check your link settings.")
    }
    #[cfg(target_os = "macos")]
    if open.status().is_ok_and(|exit| exit.success()) {
        Ok(())
    } else {
        Err("Could not open the selected browser. Check your link settings.")
    }
}

#[cfg(windows)]
fn open_external(url: &Url, aside: bool) -> Result<(), &'static str> {
    if aside {
        return Err("Opening links in Aside is available on macOS.");
    }
    #[link(name = "shell32")]
    extern "system" {
        fn ShellExecuteW(
            hwnd: isize,
            verb: *const u16,
            file: *const u16,
            params: *const u16,
            directory: *const u16,
            show: i32,
        ) -> isize;
    }
    let uri: Vec<_> = url.as_str().encode_utf16().chain([0]).collect();
    let null = std::ptr::null();
    // SAFETY: parse_link accepted an HTTP(S) URL. This is a live, NUL-terminated
    // UTF-16 string passed as the sole target to the registered URL handler.
    let result = unsafe { ShellExecuteW(0, null, uri.as_ptr(), null, null, 1) };
    if result > 32 {
        Ok(())
    } else {
        Err("Could not open the default browser.")
    }
}

#[cfg(not(any(target_os = "macos", target_os = "linux", windows)))]
fn open_external(_url: &Url, _aside: bool) -> Result<(), &'static str> {
    Err("External opening is unavailable here. Choose the in-app preview in Settings.")
}

#[tauri::command]
pub async fn desktop_open_link(
    app: AppHandle,
    url: String,
    target: String,
) -> Result<Value, &'static str> {
    let url = parse_link(&url)?;
    match target.as_str() {
        "internal" => preview(&app, url)?,
        "system" | "aside" => {
            tauri::async_runtime::spawn_blocking(move || open_external(&url, target == "aside"))
                .await
                .map_err(|_| "Browser launch interrupted.")??;
        }
        _ => return Err("Choose a link destination in Settings."),
    }
    Ok(json!({"ok": true}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_preview_rejects_unsafe_or_ambiguous_links() {
        for input in [
            "file:///etc/hosts",
            "javascript:alert(1)",
            "tauri://localhost/",
            "data:text/html,hello",
            "http://ipc.localhost/",
            "https://tauri.localhost/",
            "https://tauri.localhost./",
            "https://guest:pass@site.example/a",
            "https://@site.example",
            "https:/site.example",
            "https:///site.example",
            "http://127.1",
            "http://2130706433",
            "http://0x7f000001",
            "https://sub.localhost:8080",
            "https://printer.local",
            "https://10.1.1.1/a",
            "http://100.64.0.1/",
            "https://100.100.100.100/",
            "http://198.18.0.1/",
            "http://240.0.0.1/",
            "http://169.254.169.254/",
            "http://[::ffff:127.0.0.1]/",
            "http://[2002:7f00:1::1]/",
            "http://[2001:db8::1]/",
            "https://box.tail123.ts.net/",
            "https://service.internal/",
            "http://router.lan/",
            "http://printer.home.arpa/",
            "http://[::]/",
            "https://a.example\n/more",
            "https://a.example\\@x.example",
            "http://a.example:0/",
        ] {
            assert!(parse_link(input).is_err(), "{input}");
        }
        assert!(parse_link(&format!("https://example.org/{}", "x".repeat(8192))).is_err());
    }

    #[test]
    fn private_previews_keep_redirects_away_from_local_origins() {
        let web = parse_link("https://example.org/한글#ok").unwrap();
        let site = parse_link("https://www.example.org:8080/docs?user=private#foo").unwrap();
        let dev = parse_link("http://localhost:5173").unwrap();
        assert_eq!(
            preview_title(&site),
            "https://www.example.org:8080 — Web preview"
        );
        assert!(allowed_navigation(&web, &site));
        assert!(allowed_navigation(&dev, &dev.join("/page2").unwrap()));
        assert!(!allowed_navigation(&web, &dev));
        assert!(!allowed_navigation(&dev, &web));
        for url in [
            "http://localhost:8000",
            "http://127.0.0.1:5173",
            "http://[::1]:5173",
            "http://tauri.localhost",
            "tauri://localhost/index.html",
            "https://another:secret@example.org",
            "data:text/html,test",
        ] {
            let next = Url::parse(url).unwrap();
            assert!(!allowed_navigation(&dev, &next), "{url}");
            assert!(!allowed_navigation(&web, &next), "{url}");
        }
    }

    #[test]
    fn only_main_has_local_permissions_and_cannot_navigate_away() {
        let capability: Value =
            serde_json::from_str(include_str!("../capabilities/main.json")).unwrap();
        assert_eq!(capability["windows"], json!(["main"]));
        assert!(capability.get("remote").is_none());
        assert!(capability.get("webviews").is_none());
        for url in ["tauri://localhost/", "http://tauri.localhost/index.html"] {
            assert!(main_navigation(&Url::parse(url).unwrap()));
        }
        for url in [
            "https://example.org",
            "https://localhost/",
            "https://tauri.localhost:8888",
            "file:///tmp/file",
        ] {
            assert!(!main_navigation(&Url::parse(url).unwrap()));
        }
    }
}
