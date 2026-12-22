//! A single, disposable website view attached to the panel after a link click.
//! No page injection, guest event subscriptions, app permissions, or connection to the localhost preview proxy.
use serde::Deserialize;
use std::net::IpAddr;
use tauri::{
    webview::{NewWindowResponse, PermissionResponse, WebviewBuilder},
    Emitter, EventTarget, Manager, PhysicalPosition, PhysicalSize, Url, Webview, WebviewUrl,
};

type Invoke = tauri::ipc::Invoke<tauri::Wry>;

pub fn main_only(handler: impl Fn(Invoke) -> bool + Send + Sync + 'static) -> impl Fn(Invoke) -> bool + Send + Sync {
    move |request| {
        let label = request.message.webview_ref().label();
        let allowed = label == "main" || (crate::remote_web::is_coexist() && label == crate::remote_web::HOST_WINDOW_LABEL);
        allowed && handler(request)
    }
}

const PREFIX: &str = "site-preview-";

// Reapply the same policy for redirects and page navigation. URL parsing normalizes e.g. decimal
// IPv4 and escaped host names. This filters navigation destinations, not DNS or subresource traffic.
fn allowed(url: &Url) -> bool {
    if !matches!(url.scheme(), "http" | "https") || !url.username().is_empty() || url.password().is_some() {
        return false;
    }
    let Some(host) = url.host_str() else {
        return false;
    };
    let host = host.trim_end_matches('.');
    match host.trim_matches(['[', ']']).parse::<IpAddr>() {
        Ok(IpAddr::V4(ip)) => {
            !ip.is_loopback()
                && !ip.is_private()
                && !ip.is_link_local()
                && !ip.is_multicast()
                && !ip.is_broadcast()
                && ip.octets()[0] != 0
        }
        Ok(IpAddr::V6(ip)) => ip.segments()[0] & 0xe000 == 0x2000,
        Err(_) => host.contains('.') && !host.ends_with(".localhost") && !host.ends_with(".local"),
    }
}

#[derive(Deserialize)]
pub struct Bounds {
    x: u32,
    y: u32,
    width: u32,
    height: u32,
    #[serde(rename = "viewportHeight")]
    viewport_height: u32,
}

impl Bounds {
    fn clipped(&self, area: PhysicalSize<u32>) -> Result<(PhysicalPosition<i32>, PhysicalSize<u32>), String> {
        // WKWebView can inset the page below the macOS title bar while a native child
        // starts at the top of the whole view. The inset changes in full screen.
        let inset = if cfg!(target_os = "macos") {
            area.height.saturating_sub(self.viewport_height)
        } else {
            0
        };
        let y = self.y.saturating_add(inset);
        let width = self.width.min(area.width.saturating_sub(self.x));
        let height = self.height.min(area.height.saturating_sub(y));
        if width == 0 || height == 0 {
            return Err("Outside preview pane".into());
        }
        Ok((
            PhysicalPosition::new(self.x as i32, y as i32),
            PhysicalSize::new(width, height),
        ))
    }
}

pub fn close_guests(view: &Webview) {
    for guest in view.window().webviews() {
        if guest.label().starts_with(PREFIX) {
            let _ = guest.close();
        }
    }
}

#[tauri::command]
pub async fn web_preview(
    webview: tauri::Webview,
    id: String,
    url: Option<String>,
    bounds: Option<Bounds>,
    visible: bool,
) -> Result<(), String> {
    if webview.label() != "main" || id.is_empty() || id.len() > 48 || !id.bytes().all(|c| c.is_ascii_alphanumeric()) {
        return Err("Invalid preview".into());
    }
    let label = format!("{PREFIX}{id}");
    let window = webview.window();
    let guest = webview.get_webview(&label);
    let Some(bounds) = bounds else {
        if let Some(guest) = guest {
            guest.close().map_err(|e| e.to_string())?;
        }
        return Ok(());
    };
    if !visible {
        if let Some(guest) = guest {
            guest.hide().map_err(|e| e.to_string())?;
        }
        return Ok(());
    }
    let area = window.inner_size().map_err(|e| e.to_string())?;
    let (position, size) = bounds.clipped(area)?;
    if let Some(guest) = guest {
        guest
            .set_bounds(tauri::Rect {
                position: position.into(),
                size: size.into(),
            })
            .map_err(|e| e.to_string())?;
        return guest.show().map_err(|e| e.to_string());
    }
    let url = url
        .as_deref()
        .and_then(|s| Url::parse(s).ok())
        .filter(allowed)
        .ok_or("Unsupported site")?;
    close_guests(&webview);
    let builder = WebviewBuilder::new(label, WebviewUrl::External(url))
        .focused(false)
        .incognito(true)
        .disable_drag_drop_handler()
        .devtools(false)
        .on_navigation(allowed)
        .on_page_load(move |guest, page| {
            // Report the actual page (including redirects), never a proposed link or an
            // iframe navigation. Only the trusted main UI hears the guest's URL.
            if allowed(page.url()) {
                let _ = guest.emit_to(
                    EventTarget::webview("main"),
                    "site-preview-navigation",
                    serde_json::json!({ "id": id, "url": page.url().as_str() }),
                );
            }
        })
        .on_permission_request(|_, _| PermissionResponse::Deny)
        .on_new_window(|_, _| NewWindowResponse::Deny)
        .on_download(|_, _| false);
    window.add_child(builder, position, size).map_err(|e| e.to_string())?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_web_sites_can_open_or_redirect() {
        for site in ["https://example.org/doc?q=1#top", "http://example.com:8080/"] {
            assert!(allowed(&Url::parse(site).unwrap()));
        }
        for site in [
            "https://user:secret@example.org/",
            "https://localhost./",
            "https://tauri.localhost/",
            "https://ipc.localhost./",
            "http://127.0.0.1:16439/",
            "http://2130706433/",
            "http://192.168.1.3/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "https://printer.local/",
            "file:///tmp/a",
            "tauri://localhost/",
            "data:text/html,hi",
            "javascript:void(0)",
            "omher://terminal/name",
        ] {
            assert!(!allowed(&Url::parse(site).unwrap()), "{site}");
        }
    }

    #[test]
    fn child_starts_below_the_header_when_webkit_insets_the_viewport() {
        let b = Bounds {
            x: 1774,
            y: 88,
            width: 786,
            height: 1488,
            viewport_height: 1576,
        };
        let (origin, size) = b.clipped(PhysicalSize::new(2560, 1640)).unwrap();
        assert_eq!(origin.y, if cfg!(target_os = "macos") { 152 } else { 88 });
        assert_eq!(size.height, 1488);
        assert_eq!(b.clipped(PhysicalSize::new(2560, 1576)).unwrap().0.y, 88);
    }

    #[test]
    fn size_is_clipped_to_the_window() {
        let mut b = Bounds {
            x: 650,
            y: 50,
            width: 400,
            height: 800,
            viewport_height: 600,
        };
        let window = PhysicalSize::new(1000, 600);
        assert_eq!(b.clipped(window).unwrap().1, PhysicalSize::new(350, 550));
        b.x = u32::MAX;
        assert!(b.clipped(window).is_err());
    }
}
