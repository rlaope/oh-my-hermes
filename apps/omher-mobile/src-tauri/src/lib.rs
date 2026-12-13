use tauri::{webview::NewWindowResponse, webview::PermissionResponse, Url, WebviewWindowBuilder};

#[cfg(mobile)]
mod phone;

fn local_origin(url: &Url, scheme: &str, host: &str, port: Option<u16>) -> bool {
    url.scheme() == scheme
        && url.host_str() == Some(host)
        && url.port() == port
        && url.username().is_empty()
        && url.password().is_none()
}

fn allows_navigation(url: &Url) -> bool {
    let bundled = if cfg!(any(target_os = "android", target_os = "windows")) {
        local_origin(url, "http", "tauri.localhost", None)
    } else {
        local_origin(url, "tauri", "localhost", None)
    };
    bundled
        || cfg!(dev)
            && (local_origin(url, "http", "127.0.0.1", Some(1420))
                || local_origin(url, "http", "localhost", Some(1420)))
}

#[cfg(target_os = "ios")]
extern "C" {
    fn omher_install_media_permissions(webview: *mut std::ffi::c_void);
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let builder = tauri::Builder::default().setup(|app| {
        let window = WebviewWindowBuilder::from_config(app, &app.config().app.windows[0])?
            .on_navigation(allows_navigation)
            .on_new_window(|_, _| NewWindowResponse::Deny)
            .on_permission_request(|_, _| PermissionResponse::Deny)
            .build()?;

        #[cfg(target_os = "ios")]
        window.with_webview(|webview| {
            // The Xcode target links the delegate overlay. The handle stays on the UI thread.
            unsafe { omher_install_media_permissions(webview.inner()) }
        })?;
        #[cfg(not(target_os = "ios"))]
        let _ = window;
        Ok(())
    });
    #[cfg(mobile)]
    let builder = phone::configure(builder);
    let app = builder
        .build(tauri::generate_context!())
        .expect("failed to build the omher phone shell");
    app.run(|_app, _event| {
        #[cfg(mobile)]
        if matches!(_event, tauri::RunEvent::Exit) {
            phone::disconnect_all(_app);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn navigation_stays_on_the_shell_origin() {
        let local = if cfg!(any(target_os = "android", target_os = "windows")) {
            "http://tauri.localhost/"
        } else {
            "tauri://localhost/"
        };
        assert!(allows_navigation(&Url::parse(local).unwrap()));
        for url in [
            "https://example.org/",
            "https://tauri.localhost/",
            "http://tauri.localhost.example.org/",
            "http://tauri.localhost:1420/",
            "tauri://localhost:1420/",
            "tauri://user@localhost/",
            "http://127.0.0.1:43210/",
            "file:///etc/passwd",
            "javascript:void(0)",
            "blob:tauri://localhost/123",
        ] {
            assert!(!allows_navigation(&Url::parse(url).unwrap()), "{url}");
        }
        assert_eq!(
            allows_navigation(&Url::parse("http://127.0.0.1:1420/").unwrap()),
            cfg!(dev)
        );
    }
}
