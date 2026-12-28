//! Only embedded, reviewed app artwork can reach AppKit. Neither a local
//! path nor renderer-supplied image data is accepted.
use serde_json::Value;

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
    use super::icon;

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
