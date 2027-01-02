//! AppKit receives only embedded app artwork or a bounded transparency
//! percentage for the invoking main window.
use serde_json::Value;

fn zoom_factor(percent: u8) -> Result<f64, String> {
    if !(75..=125).contains(&percent) || !percent.is_multiple_of(5) {
        return Err("Invalid UI zoom.".into());
    }
    Ok(f64::from(percent) / 100.0)
}

// The main_only handler admits app windows only. Never accept a target label.
#[tauri::command]
pub fn desktop_zoom(webview: tauri::Webview, percent: u8) -> Result<(), String> {
    webview
        .set_zoom(zoom_factor(percent)?)
        .map_err(|e| e.to_string())
}

#[tauri::command]
pub fn desktop_transparency(webview: tauri::Webview, transparency: u8) -> Result<Value, String> {
    if webview.label() != "main" {
        return Err("Only the main window can change its transparency.".into());
    }
    #[cfg(target_os = "macos")]
    {
        extern "C" {
            fn omh_window_transparency(handle: *mut std::ffi::c_void, percent: u8) -> bool;
        }
        let window = webview.window();
        let handle = window.ns_window().map_err(|e| e.to_string())?;
        // SAFETY: AppKit receives the invoking window's NSWindow handle
        // synchronously, then keeps only a weak reference for display changes.
        if !unsafe { omh_window_transparency(handle, transparency) } {
            return Err("Could not adjust window transparency.".into());
        }
        Ok(serde_json::json!({"ok": true}))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = transparency;
        Err("Window transparency requires macOS.".into())
    }
}

fn icon(variant: &str) -> Result<Option<&'static [u8]>, String> {
    macro_rules! artwork {
        ($name:literal) => {
            include_bytes!(concat!("../../ui/assets/appearance/", $name, ".svg"))
        };
    }
    Ok(Some(match variant {
        "classic" => return Ok(None), // Restore the packaged, multi-size icon.
        "pearl" => artwork!("pearl"),
        "glass" => artwork!("glass"),
        "amethyst" => artwork!("amethyst"),
        "obsidian" => artwork!("obsidian"),
        "wine" => artwork!("wine"),
        "amber" => artwork!("amber"),
        "tide" => artwork!("tide"),
        _ => return Err("Choose an available Dock icon.".into()),
    }))
}

#[tauri::command]
pub fn desktop_icon(webview: tauri::Webview, variant: String) -> Result<Value, String> {
    if webview.label() != "main" {
        return Err("Only the main window can change the Dock icon.".into());
    }
    let artwork = icon(&variant)?;
    #[cfg(target_os = "macos")]
    {
        extern "C" {
            fn omh_dock_icon(data: *const u8, len: usize) -> bool;
        }
        let (data, len) = artwork.map_or((std::ptr::null(), 0), |svg| (svg.as_ptr(), svg.len()));
        // SAFETY: the byte range is static and AppKit copies the supplied data
        // before returning. A null pointer with zero length resets the icon.
        if !unsafe { omh_dock_icon(data, len) } {
            return Err("macOS could not display this Dock icon.".into());
        }
        Ok(serde_json::json!({"ok": true}))
    }
    #[cfg(not(target_os = "macos"))]
    {
        let _ = artwork;
        Err("Dock icon changes require macOS.".into())
    }
}

#[cfg(test)]
mod tests {
    use super::{icon, zoom_factor};

    #[test]
    fn zoom_accepts_only_supported_steps() {
        for n in 0..=u8::MAX {
            if (75..=125).step_by(5).any(|step| step == n) {
                assert_eq!(zoom_factor(n).unwrap(), f64::from(n) / 100.0);
            } else {
                assert!(zoom_factor(n).is_err());
            }
        }
    }

    #[test]
    fn dock_choices_only_load_bundled_assets() {
        assert!(icon("classic").unwrap().is_none());
        assert_eq!(
            include_str!("../../ui/assets/appearance/classic.svg"),
            include_str!("../../icon.svg")
        );
        for variant in [
            "pearl", "glass", "amethyst", "obsidian", "wine", "amber", "tide",
        ] {
            let bytes = icon(variant).unwrap().unwrap();
            assert!(bytes.starts_with(b"<svg "));
        }
        for invalid in ["", "glass.svg", "../classic", "file:///icon", "Glass"] {
            assert!(icon(invalid).is_err());
        }
    }
}
